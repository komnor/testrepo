from __future__ import annotations

import ast
import hashlib
import importlib
import importlib.util
import inspect
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Final


SUPPORTED_BINOPS: Final = {
    ast.Add: lambda left, right: left + right,
    ast.Sub: lambda left, right: left - right,
    ast.Mult: lambda left, right: left * right,
    ast.Div: lambda left, right: left / right,
}

CAPITALS: Final = {
    "france": "Paris",
    "germany": "Berlin",
    "italy": "Rome",
    "spain": "Madrid",
}

CAPITAL_QUESTION_PATTERN: Final = re.compile(r"^(?:what is )?the capital of (?P<country>[a-z ]+)\??$")
ARITHMETIC_PATTERN: Final = re.compile(r"^[\d\s\+\-\*\/\(\)\.]+$")


class AlgorithmError(ValueError):
    """Raised when the production-shaped algorithm cannot solve a prompt."""


@dataclass(frozen=True)
class AlgorithmConfig:
    algorithm_name: str = "support-triage"
    algorithm_version: str = "v5"
    mode: str = "production"
    router_version: str = "triage-router-v4"
    knowledge_base_version: str = "support-service-contract-2026-03"
    normalize_whitespace: bool = True
    normalize_case: bool = True
    fallback_strategy: str = "error"
    enable_arithmetic: bool = True
    enable_geography: bool = True
    implementation_module: str | None = "src.production_inference"
    implementation_callable: str = "predict_ticket"

    def to_public_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["config_fingerprint"] = self.config_fingerprint()
        return payload

    def config_fingerprint(self) -> str:
        serialized = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:12]


class LegacyDemoAlgorithm:
    def __init__(self, config: AlgorithmConfig | None = None) -> None:
        self.config = config or AlgorithmConfig(mode="legacy-builtin", implementation_module=None)

    def solve(self, input_text: str) -> str:
        normalized = self._normalize_input(input_text)
        route = self._route(normalized)

        if route == "geography":
            return self._solve_capital_question(normalized, original_input=input_text)
        if route == "arithmetic":
            return self._solve_arithmetic(normalized)
        if self.config.fallback_strategy == "echo":
            return normalized
        raise AlgorithmError(f"Unsupported input for routed task set: {input_text}")

    def _normalize_input(self, input_text: str) -> str:
        value = input_text.strip() if self.config.normalize_whitespace else input_text
        if self.config.normalize_case:
            return re.sub(r"\s+", " ", value)
        return value

    def _route(self, normalized_input: str) -> str:
        lowered = normalized_input.lower()
        if self.config.enable_geography and (
            lowered.startswith("capital of ") or CAPITAL_QUESTION_PATTERN.match(lowered)
        ):
            return "geography"
        if self.config.enable_arithmetic and ARITHMETIC_PATTERN.match(normalized_input):
            return "arithmetic"
        return "fallback"

    def _solve_capital_question(self, normalized_input: str, *, original_input: str) -> str:
        lowered = normalized_input.lower().rstrip("?")
        if lowered.startswith("capital of "):
            country = lowered.removeprefix("capital of ").strip()
        else:
            match = CAPITAL_QUESTION_PATTERN.match(lowered)
            if match is None:
                raise AlgorithmError(f"Unsupported geography prompt: {original_input}")
            country = match.group("country").strip()

        try:
            return CAPITALS[country]
        except KeyError as exc:
            raise AlgorithmError(f"Unsupported geography prompt: {original_input}") from exc

    def _solve_arithmetic(self, expression: str) -> str:
        try:
            parsed = ast.parse(expression, mode="eval")
        except SyntaxError as exc:
            raise AlgorithmError(f"Unsupported input: {expression}") from exc

        value = self._evaluate_node(parsed.body)
        if int(value) == value:
            return str(int(value))
        return str(value)

    def _evaluate_node(self, node: ast.AST) -> float:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -self._evaluate_node(node.operand)
        if isinstance(node, ast.BinOp):
            operator_type = type(node.op)
            if operator_type not in SUPPORTED_BINOPS:
                raise AlgorithmError(f"Unsupported arithmetic operator: {operator_type.__name__}")
            left = self._evaluate_node(node.left)
            right = self._evaluate_node(node.right)
            return SUPPORTED_BINOPS[operator_type](left, right)
        raise AlgorithmError(f"Unsupported arithmetic expression node: {type(node).__name__}")


def build_algorithm_solver(config: AlgorithmConfig) -> Callable[[str], str]:
    if config.mode == "legacy-builtin":
        return LegacyDemoAlgorithm(config).solve
    if config.implementation_module:
        return _load_external_algorithm(config)
    raise AlgorithmError("Production algorithm requires an implementation module or callable entrypoint.")


def _load_external_algorithm(config: AlgorithmConfig) -> Callable[[str], str]:
    module = _import_module(config.implementation_module)
    target = getattr(module, config.implementation_callable, None)
    if target is None:
        raise AlgorithmError(
            f"Algorithm module '{config.implementation_module}' does not define '{config.implementation_callable}'."
        )

    if inspect.isclass(target):
        instance = _instantiate_algorithm_class(target, config)
        if not hasattr(instance, "solve"):
            raise AlgorithmError(
                f"Algorithm class '{config.implementation_callable}' must define a solve() method."
            )
        return lambda input_text: str(instance.solve(input_text))

    if callable(target):
        return _wrap_algorithm_callable(target, config)

    raise AlgorithmError(
        f"Algorithm target '{config.implementation_callable}' in '{config.implementation_module}' is not callable."
    )


def _import_module(module_reference: str):
    path = Path(module_reference)
    if path.suffix == ".py" and path.exists():
        module_name = f"dynamic_algorithm_{path.stem}"
        spec = importlib.util.spec_from_file_location(module_name, path)
        if spec is None or spec.loader is None:
            raise AlgorithmError(f"Unable to import algorithm module from path: {module_reference}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    return importlib.import_module(module_reference)


def _instantiate_algorithm_class(target: type, config: AlgorithmConfig):
    try:
        return target(config)
    except TypeError:
        try:
            return target()
        except TypeError as exc:
            raise AlgorithmError(
                f"Algorithm class '{target.__name__}' must be instantiable with no args or AlgorithmConfig."
            ) from exc


def _wrap_algorithm_callable(target: Callable, config: AlgorithmConfig) -> Callable[[str], str]:
    signature = inspect.signature(target)
    if len(signature.parameters) >= 2:
        return lambda input_text: str(target(input_text, config))
    return lambda input_text: str(target(input_text))


ReferenceAlgorithm = build_algorithm_solver
