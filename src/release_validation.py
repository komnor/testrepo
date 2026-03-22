from __future__ import annotations

import argparse
import json
import os
import shlex
from pathlib import Path

from src.benchmark_runner import BenchmarkRunResult, run_benchmark, write_results
from src.bootstrap_release_validation_env import PLACEHOLDER_API_KEY, PLACEHOLDER_ENDPOINT
from src.catalog import CatalogValidationError
from src.catalog_export import export_catalog
from src.production_inference import DEFAULT_HEALTHCHECK_INPUT, healthcheck
from src.solver import SolverError


REQUIRED_PRODUCTION_ENV_VARS = (
    "BENCHMARK_PRODUCTION_ENDPOINT",
    "BENCHMARK_PRODUCTION_API_KEY",
)
PLACEHOLDER_PRODUCTION_ENV_VARS = {
    "BENCHMARK_PRODUCTION_ENDPOINT": PLACEHOLDER_ENDPOINT,
    "BENCHMARK_PRODUCTION_API_KEY": PLACEHOLDER_API_KEY,
}


def load_env_file(path: str | Path) -> dict[str, str]:
    env_path = Path(path)
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError as exc:
        raise ValueError(f"Environment file was not found: {env_path}") from exc

    loaded: dict[str, str] = {}
    for line_number, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError(f"Environment file {env_path} has invalid line {line_number}: {raw_line}")
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if not key:
            raise ValueError(f"Environment file {env_path} has blank key on line {line_number}.")
        os.environ[key] = value
        loaded[key] = value
    return loaded


def format_release_validation_command(*, env_file: str | Path | None = None) -> str:
    command = (
        'python -m src.release_validation '
        'benchmarks/sources/incident_regressions.jsonl '
        'benchmarks/generated/2026-03-staging-regressions.json '
        'artifacts/2026-03-staging-regressions-results.json '
        '--catalog-version 2026-03-staging-regressions '
        '--algorithm-version v5'
    )
    if env_file is not None:
        command = f"{command} --env-file {shlex.quote(str(env_file))}"
    return command


def format_credentials_next_step(*, env_file: str | Path | None = None) -> str:
    env_file_text = str(env_file) if env_file is not None else '.env.production.local'
    return (
        'Next step:\n'
        f'1. Open {env_file_text} and replace BENCHMARK_PRODUCTION_ENDPOINT / '
        'BENCHMARK_PRODUCTION_API_KEY with real staging or production values.\n'
        f'2. Re-run: {format_release_validation_command(env_file=env_file)}'
    )


def validate_required_env() -> None:
    missing = [key for key in REQUIRED_PRODUCTION_ENV_VARS if not os.getenv(key)]
    if missing:
        joined = ", ".join(missing)
        raise ValueError(f"Missing required production environment variables: {joined}")

    placeholder_keys = [
        key for key, placeholder in PLACEHOLDER_PRODUCTION_ENV_VARS.items() if os.getenv(key) == placeholder
    ]
    if placeholder_keys:
        joined = ", ".join(placeholder_keys)
        raise ValueError(
            "Replace placeholder production environment values before running release validation: "
            f"{joined}"
        )


def run_release_validation(
    *,
    source_path: str | Path,
    generated_catalog_path: str | Path,
    results_output_path: str | Path,
    catalog_version: str,
    healthcheck_input: str = DEFAULT_HEALTHCHECK_INPUT,
    algorithm_version: str = "v5",
    env_file: str | Path | None = None,
) -> BenchmarkRunResult:
    if env_file is not None:
        load_env_file(env_file)
    validate_required_env()
    healthcheck(input_text=healthcheck_input)
    export_catalog(source_path, generated_catalog_path, catalog_version=catalog_version)
    result = run_benchmark(
        generated_catalog_path,
        solver_name="algorithm",
        algorithm_version=algorithm_version,
        algorithm_mode="production-service",
        algorithm_module="src.production_inference",
        algorithm_callable="predict_ticket",
    )
    output_path = Path(results_output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    write_results(result, output_path)
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="release-validation",
        description="Healthcheck the configured production inference service, regenerate a versioned catalog, and run the benchmark.",
    )
    parser.add_argument("source", help="Path to the incident/regression JSONL source file.")
    parser.add_argument("generated_catalog", help="Path to write the generated benchmark catalog JSON file.")
    parser.add_argument("results_output", help="Path to write the benchmark results JSON file.")
    parser.add_argument("--catalog-version", required=True, help="Version label recorded in the generated catalog.")
    parser.add_argument(
        "--healthcheck-input",
        default=DEFAULT_HEALTHCHECK_INPUT,
        help="Sample input sent to the configured production inference endpoint before the benchmark run.",
    )
    parser.add_argument(
        "--algorithm-version",
        default="v5",
        help="Algorithm version identifier recorded in the benchmark results.",
    )
    parser.add_argument(
        "--env-file",
        help="Optional dotenv-style file used to populate BENCHMARK_PRODUCTION_* variables before validation.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = run_release_validation(
            source_path=args.source,
            generated_catalog_path=args.generated_catalog,
            results_output_path=args.results_output,
            catalog_version=args.catalog_version,
            healthcheck_input=args.healthcheck_input,
            algorithm_version=args.algorithm_version,
            env_file=args.env_file,
        )
    except (CatalogValidationError, SolverError, ValueError) as exc:
        print(f"Release validation failed: {exc}")
        if args.env_file:
            print()
            print(format_credentials_next_step(env_file=args.env_file))
        return 2

    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.failed_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
