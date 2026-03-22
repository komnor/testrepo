from __future__ import annotations

import shlex
import subprocess
from dataclasses import dataclass
from typing import Callable, Final

from src.algorithm import AlgorithmConfig, AlgorithmError, build_algorithm_solver


class SolverError(ValueError):
    """Raised when a benchmark solver cannot handle an input."""


@dataclass(frozen=True)
class SolverAdapter:
    name: str
    solve: Callable[[str], str]
    description: str
    config: dict[str, object]


@dataclass(frozen=True)
class SolverDefinition:
    name: str
    description: str
    requires_command: bool = False
    uses_algorithm_config: bool = False


SOLVER_DEFINITIONS: Final = {
    "builtin": SolverDefinition(
        name="builtin",
        description="Legacy deterministic demo solver kept for backwards compatibility.",
    ),
    "echo": SolverDefinition(
        name="echo",
        description="Returns the input text unchanged after trimming whitespace.",
    ),
    "command": SolverDefinition(
        name="command",
        description="Runs an external command once per case, sending the benchmark input to stdin.",
        requires_command=True,
    ),
    "algorithm": SolverDefinition(
        name="algorithm",
        description="Algorithm adapter that can use the in-repo implementation or a provided Python module/class/function with the same typed config contract.",
        uses_algorithm_config=True,
    ),
}


def get_solver(
    name: str,
    *,
    command: str | None = None,
    timeout_seconds: float = 5.0,
    working_directory: str | None = None,
    algorithm_version: str = "v5",
    algorithm_mode: str = "production",
    normalize_whitespace: bool = True,
    algorithm_module: str | None = None,
    algorithm_callable: str = "predict_ticket",
) -> SolverAdapter:
    definition = _get_solver_definition(name)
    if definition.uses_algorithm_config:
        if command:
            raise SolverError("Solver 'algorithm' does not accept --solver-command; use --algorithm-module/--algorithm-callable for Python integrations.")
        config_kwargs = {
            "algorithm_version": algorithm_version,
            "mode": algorithm_mode,
            "normalize_whitespace": normalize_whitespace,
        }
        if algorithm_module is not None:
            config_kwargs["implementation_module"] = algorithm_module
        if algorithm_callable != "predict_ticket" or algorithm_module is not None:
            config_kwargs["implementation_callable"] = algorithm_callable
        config = AlgorithmConfig(**config_kwargs)
        return SolverAdapter(
            name=definition.name,
            solve=_build_in_repo_algorithm_solver(config),
            description=definition.description,
            config=config.to_public_dict(),
        )
    if definition.requires_command:
        if not command:
            raise SolverError(f"Solver '{name}' requires --solver-command to be provided.")
        return SolverAdapter(
            name=definition.name,
            solve=_build_command_solver(command, timeout_seconds=timeout_seconds, working_directory=working_directory),
            description=definition.description,
            config={
                "command": command,
                "timeout_seconds": timeout_seconds,
                "working_directory": working_directory,
            },
        )
    if command:
        raise SolverError(f"Solver '{name}' does not accept --solver-command.")
    if name == "builtin":
        config = AlgorithmConfig(
            algorithm_version="v1",
            mode="legacy-builtin",
            implementation_module=None,
            implementation_callable="solve",
        )
        return SolverAdapter(
            name="builtin",
            solve=_build_in_repo_algorithm_solver(config),
            description=definition.description,
            config={"algorithm_name": "hybrid-reasoner", "algorithm_version": "v1", "mode": "legacy-builtin"},
        )
    if name == "echo":
        return SolverAdapter(
            name="echo",
            solve=lambda input_text: input_text.strip(),
            description=definition.description,
            config={},
        )
    raise SolverError(f"Unknown solver '{name}'.")


def list_solver_names() -> tuple[str, ...]:
    return tuple(sorted(SOLVER_DEFINITIONS))


def describe_solver(name: str) -> str:
    return _get_solver_definition(name).description


def _get_solver_definition(name: str) -> SolverDefinition:
    try:
        return SOLVER_DEFINITIONS[name]
    except KeyError as exc:
        available = ", ".join(sorted(SOLVER_DEFINITIONS))
        raise SolverError(f"Unknown solver '{name}'. Available solvers: {available}") from exc


def _build_in_repo_algorithm_solver(config: AlgorithmConfig) -> Callable[[str], str]:
    solve = build_algorithm_solver(config)

    def solve_with_algorithm(input_text: str) -> str:
        try:
            return solve(input_text)
        except AlgorithmError as exc:
            raise SolverError(str(exc)) from exc

    return solve_with_algorithm


def _build_command_solver(
    command: str,
    *,
    timeout_seconds: float,
    working_directory: str | None,
) -> Callable[[str], str]:
    command_args = shlex.split(command)
    if not command_args:
        raise SolverError("Solver 'command' requires a non-empty --solver-command value.")

    def solve_with_command(input_text: str) -> str:
        try:
            process = subprocess.run(
                command_args,
                input=f"{input_text}\n",
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout_seconds,
                cwd=working_directory,
            )
        except subprocess.TimeoutExpired as exc:
            raise SolverError(
                f"Command solver timed out after {timeout_seconds} seconds."
            ) from exc
        if process.returncode != 0:
            stderr = process.stderr.strip() or "<no stderr>"
            raise SolverError(
                f"Command solver exited with code {process.returncode}: {stderr}"
            )
        return process.stdout.strip()

    return solve_with_command
