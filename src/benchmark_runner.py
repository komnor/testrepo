from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable

from src.catalog import BenchmarkCase, CatalogValidationError, load_catalog
from src.solver import SolverError, get_solver, list_solver_names


@dataclass(frozen=True)
class BenchmarkCaseResult:
    case_id: str
    input_text: str
    expected_output: str
    actual_output: str
    exact_match: bool
    normalized_match: bool
    similarity_score: float
    passed: bool


@dataclass(frozen=True)
class BenchmarkRunResult:
    catalog_path: Path
    solver_name: str
    solver_description: str
    solver_config: dict[str, object]
    case_results: tuple[BenchmarkCaseResult, ...]

    @property
    def case_count(self) -> int:
        return len(self.case_results)

    @property
    def passed_count(self) -> int:
        return sum(result.passed for result in self.case_results)

    @property
    def failed_count(self) -> int:
        return self.case_count - self.passed_count

    @property
    def score(self) -> float:
        if self.case_count == 0:
            return 0.0
        return self.passed_count / self.case_count

    @property
    def exact_match_rate(self) -> float:
        if self.case_count == 0:
            return 0.0
        return sum(result.exact_match for result in self.case_results) / self.case_count

    @property
    def normalized_match_rate(self) -> float:
        if self.case_count == 0:
            return 0.0
        return sum(result.normalized_match for result in self.case_results) / self.case_count

    @property
    def average_similarity_score(self) -> float:
        if self.case_count == 0:
            return 0.0
        return sum(result.similarity_score for result in self.case_results) / self.case_count

    def to_dict(self) -> dict[str, object]:
        return {
            "catalog_path": str(self.catalog_path),
            "solver_name": self.solver_name,
            "solver_description": self.solver_description,
            "solver_config": self.solver_config,
            "case_count": self.case_count,
            "passed_count": self.passed_count,
            "failed_count": self.failed_count,
            "score": self.score,
            "exact_match_rate": self.exact_match_rate,
            "normalized_match_rate": self.normalized_match_rate,
            "average_similarity_score": self.average_similarity_score,
            "case_results": [asdict(case_result) for case_result in self.case_results],
        }


def run_benchmark(
    catalog_path: str | Path,
    *,
    solver_name: str = "builtin",
    solver_command: str | None = None,
    solver_timeout_seconds: float = 5.0,
    solver_working_directory: str | None = None,
    algorithm_version: str = "v5",
    algorithm_mode: str = "production",
    normalize_whitespace: bool = True,
    algorithm_module: str | None = None,
    algorithm_callable: str = "predict_ticket",
) -> BenchmarkRunResult:
    path = Path(catalog_path)
    catalog = load_catalog(path)
    solver = get_solver(
        solver_name,
        command=solver_command,
        timeout_seconds=solver_timeout_seconds,
        working_directory=solver_working_directory,
        algorithm_version=algorithm_version,
        algorithm_mode=algorithm_mode,
        normalize_whitespace=normalize_whitespace,
        algorithm_module=algorithm_module,
        algorithm_callable=algorithm_callable,
    )
    case_results = tuple(_evaluate_case(case, solver.solve) for case in catalog.cases)
    return BenchmarkRunResult(
        catalog_path=path,
        solver_name=solver.name,
        solver_description=solver.description,
        solver_config=solver.config,
        case_results=case_results,
    )


def write_results(result: BenchmarkRunResult, output_path: str | Path) -> None:
    path = Path(output_path)
    path.write_text(json.dumps(result.to_dict(), indent=2, sort_keys=True), encoding="utf-8")


def _evaluate_case(case: BenchmarkCase, solve_case: Callable[[str], str]) -> BenchmarkCaseResult:
    actual_output = solve_case(case.input_text)
    exact_match = actual_output == case.expected_output
    normalized_match = _normalize_text(actual_output) == _normalize_text(case.expected_output)
    similarity_score = SequenceMatcher(a=actual_output, b=case.expected_output).ratio()
    return BenchmarkCaseResult(
        case_id=case.case_id,
        input_text=case.input_text,
        expected_output=case.expected_output,
        actual_output=actual_output,
        exact_match=exact_match,
        normalized_match=normalized_match,
        similarity_score=similarity_score,
        passed=normalized_match,
    )


def _normalize_text(value: str) -> str:
    return value.strip().casefold()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="benchmark-runner",
        description="Validate a benchmark catalog and evaluate each benchmark case.",
    )
    parser.add_argument("catalog", help="Path to the benchmark manifest JSON file.")
    parser.add_argument(
        "--solver",
        default="builtin",
        choices=list_solver_names(),
        help="Named solver implementation to use during benchmark evaluation.",
    )
    parser.add_argument(
        "--solver-command",
        help="External command to run when a command-based solver is selected. The benchmark input is passed on stdin.",
    )
    parser.add_argument(
        "--solver-timeout-seconds",
        type=float,
        default=5.0,
        help="Timeout in seconds for command-based solvers.",
    )
    parser.add_argument(
        "--solver-working-directory",
        help="Optional working directory for command-based solvers.",
    )
    parser.add_argument(
        "--algorithm-version",
        default="v5",
        help="Version identifier recorded when using the production algorithm solver.",
    )
    parser.add_argument(
        "--algorithm-mode",
        default="production",
        help="Mode identifier recorded when using the algorithm solver. Use legacy-builtin only for the backwards-compatible demo solver.",
    )
    parser.add_argument(
        "--algorithm-module",
        help="Optional Python module path or .py file used to provide a real algorithm implementation for the algorithm solver.",
    )
    parser.add_argument(
        "--algorithm-callable",
        default="predict_ticket",
        help="Function or class name inside --algorithm-module to use for the algorithm solver.",
    )
    parser.add_argument(
        "--no-normalize-whitespace",
        action="store_true",
        help="Disable whitespace trimming inside the in-repo algorithm solver.",
    )
    parser.add_argument(
        "--format",
        default="text",
        choices=("text", "json"),
        help="Output format for benchmark results.",
    )
    parser.add_argument(
        "--results-output",
        help="Optional path to write JSON benchmark results for later comparison or trend tracking.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        result = run_benchmark(
            args.catalog,
            solver_name=args.solver,
            solver_command=args.solver_command,
            solver_timeout_seconds=args.solver_timeout_seconds,
            solver_working_directory=args.solver_working_directory,
            algorithm_version=args.algorithm_version,
            algorithm_mode=args.algorithm_mode,
            normalize_whitespace=not args.no_normalize_whitespace,
            algorithm_module=args.algorithm_module,
            algorithm_callable=args.algorithm_callable,
        )
    except CatalogValidationError as exc:
        print(f"Catalog validation failed: {exc}", file=sys.stderr)
        return 2
    except SolverError as exc:
        print(f"Benchmark execution failed: {exc}", file=sys.stderr)
        return 3

    if args.results_output:
        write_results(result, args.results_output)

    if args.format == "json":
        print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    else:
        print(
            f"Benchmark results for {result.catalog_path} using solver '{result.solver_name}': "
            f"{result.passed_count}/{result.case_count} passed ({result.score:.0%}), "
            f"exact-match {result.exact_match_rate:.0%}, "
            f"normalized-match {result.normalized_match_rate:.0%}, "
            f"avg-similarity {result.average_similarity_score:.2f}"
        )
        for case_result in result.case_results:
            status = "PASS" if case_result.passed else "FAIL"
            print(
                f"- [{status}] {case_result.case_id}: expected={case_result.expected_output!r} "
                f"actual={case_result.actual_output!r} similarity={case_result.similarity_score:.2f}"
            )

    return 0 if result.failed_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
