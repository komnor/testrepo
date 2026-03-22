from __future__ import annotations

import argparse
import shlex
from pathlib import Path

TEMPLATE_PATH = Path('.env.production.example')
DEFAULT_DESTINATION = Path('.env.production.local')
PLACEHOLDER_ENDPOINT = 'https://your-inference-service.example.com/infer'
PLACEHOLDER_API_KEY = 'replace-with-real-token'
DEFAULT_TIMEOUT_SECONDS = 5.0


def bootstrap_env_file(
    destination: str | Path = DEFAULT_DESTINATION,
    *,
    endpoint: str = PLACEHOLDER_ENDPOINT,
    api_key: str = PLACEHOLDER_API_KEY,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    force: bool = False,
) -> Path:
    destination_path = Path(destination)
    if destination_path.exists() and not force:
        raise ValueError(f'Environment file already exists: {destination_path}')

    content = (
        '# Local-only release-validation environment file. Do not commit real secrets.\n'
        '# Replace the placeholder endpoint and API key before running release validation.\n'
        f'BENCHMARK_PRODUCTION_ENDPOINT={endpoint}\n'
        f'BENCHMARK_PRODUCTION_API_KEY={api_key}\n'
        f'BENCHMARK_PRODUCTION_TIMEOUT_SECONDS={timeout_seconds}\n'
    )
    destination_path.write_text(content, encoding='utf-8')
    return destination_path


def format_next_step(destination: str | Path) -> str:
    destination_path = Path(destination)
    quoted_destination = shlex.quote(str(destination_path))
    return (
        f'Created {destination_path}.\n\n'
        'Next step:\n'
        f'1. Edit {destination_path} and replace BENCHMARK_PRODUCTION_ENDPOINT / '
        'BENCHMARK_PRODUCTION_API_KEY with your real staging or production values.\n'
        '2. Run:\n'
        '   python -m src.release_validation '
        'benchmarks/sources/incident_regressions.jsonl '
        'benchmarks/generated/2026-03-staging-regressions.json '
        'artifacts/2026-03-staging-regressions-results.json '
        '--catalog-version 2026-03-staging-regressions '
        f'--algorithm-version v5 --env-file {quoted_destination}'
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='bootstrap-release-validation-env',
        description='Create a local .env file for release validation from placeholder or provided values.',
    )
    parser.add_argument(
        '--destination',
        default=str(DEFAULT_DESTINATION),
        help='Path to the local env file to create.',
    )
    parser.add_argument('--endpoint', default=PLACEHOLDER_ENDPOINT, help='Production/staging inference endpoint URL.')
    parser.add_argument('--api-key', default=PLACEHOLDER_API_KEY, help='Production/staging API key placeholder or value.')
    parser.add_argument(
        '--timeout-seconds',
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help='Timeout recorded in the local env file.',
    )
    parser.add_argument('--force', action='store_true', help='Overwrite the destination file if it already exists.')
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        path = bootstrap_env_file(
            destination=args.destination,
            endpoint=args.endpoint,
            api_key=args.api_key,
            timeout_seconds=args.timeout_seconds,
            force=args.force,
        )
    except ValueError as exc:
        print(f'Bootstrap failed: {exc}')
        return 2
    print(format_next_step(path))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
