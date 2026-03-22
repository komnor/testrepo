import contextlib
import json
import os
import subprocess
import sys
import threading
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from src.release_validation import (
    format_credentials_next_step,
    format_release_validation_command,
    load_env_file,
    run_release_validation,
    validate_required_env,
)


@contextlib.contextmanager
def serve_release_validation_responses(responses: dict[str, dict[str, str]]):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            content_length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(content_length).decode("utf-8"))
            self.server.seen_requests.append(payload)  # type: ignore[attr-defined]
            decision = responses[payload["input"]]
            body = json.dumps({"decision": decision}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args) -> None:  # noqa: A003
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.seen_requests = []  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{server.server_port}/infer"
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()


class ReleaseValidationTests(unittest.TestCase):

    def test_load_env_file_populates_production_variables(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = Path(tmpdir) / ".env.production"
            env_path.write_text(
                "BENCHMARK_PRODUCTION_ENDPOINT=https://example.test/infer\nBENCHMARK_PRODUCTION_API_KEY=test-token\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {}, clear=True):
                loaded = load_env_file(env_path)
                self.assertEqual(os.environ["BENCHMARK_PRODUCTION_API_KEY"], "test-token")

        self.assertEqual(loaded["BENCHMARK_PRODUCTION_ENDPOINT"], "https://example.test/infer")

    def test_format_release_validation_command_includes_env_file(self) -> None:
        command = format_release_validation_command(env_file='.env.production.local')

        self.assertIn('python -m src.release_validation', command)
        self.assertIn('--env-file .env.production.local', command)

    def test_format_credentials_next_step_mentions_file_and_command(self) -> None:
        message = format_credentials_next_step(env_file='.env.production.local')

        self.assertIn('Next step:', message)
        self.assertIn('Open .env.production.local', message)
        self.assertIn('--env-file .env.production.local', message)

    def test_validate_required_env_rejects_placeholder_values(self) -> None:
        with mock.patch.dict(
            os.environ,
            {
                'BENCHMARK_PRODUCTION_ENDPOINT': 'https://your-inference-service.example.com/infer',
                'BENCHMARK_PRODUCTION_API_KEY': 'replace-with-real-token',
            },
            clear=True,
        ):
            with self.assertRaisesRegex(ValueError, 'Replace placeholder production environment values'):
                validate_required_env()

    def test_cli_prints_next_step_when_placeholder_values_are_used(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = Path(tmpdir) / '.env.production.local'
            env_path.write_text(
                'BENCHMARK_PRODUCTION_ENDPOINT=https://your-inference-service.example.com/infer\n'
                'BENCHMARK_PRODUCTION_API_KEY=replace-with-real-token\n',
                encoding='utf-8',
            )
            completed = subprocess.run(
                [
                    sys.executable,
                    '-m',
                    'src.release_validation',
                    'benchmarks/sources/incident_regressions.jsonl',
                    str(Path(tmpdir) / 'generated.json'),
                    str(Path(tmpdir) / 'results.json'),
                    '--catalog-version',
                    '2026-03-staging-regressions',
                    '--env-file',
                    str(env_path),
                ],
                capture_output=True,
                check=False,
                text=True,
            )

        self.assertEqual(completed.returncode, 2)
        self.assertIn('Release validation failed:', completed.stdout)
        self.assertIn('Next step:', completed.stdout)
        self.assertIn(str(env_path), completed.stdout)

    def test_run_release_validation_healthchecks_exports_and_benchmarks(self) -> None:
        responses = {
            "Monthly billing report shows duplicate invoice lines for annual renewals and finance cannot send statements.": {
                "next_action": "open-billing-investigation",
                "priority": "sev2",
                "queue": "billing-ops",
            },
            "Checkout API started returning 500s right after the 14:05 UTC deploy. Multiple enterprise customers are blocked from purchasing and support has no workaround.": {
                "next_action": "rollback-latest-deploy",
                "priority": "sev1",
                "queue": "platform-oncall",
            },
            "Customers report suspicious SSO token reuse after the IdP rollout. Security considers this a potential breach affecting admin logins.": {
                "next_action": "revoke-sessions-and-page-identity",
                "priority": "sev1",
                "queue": "identity",
            },
            "The revenue dashboard export is missing APAC rows after the nightly ETL sync completed late, and execs need numbers for the board deck.": {
                "next_action": "backfill-and-monitor",
                "priority": "sev1",
                "queue": "data-platform",
            },
            "Password reset email copy needs a documentation tweak before next week's help-center refresh.": {
                "next_action": "create-owned-follow-up",
                "priority": "sev4",
                "queue": "identity",
            },
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            generated_catalog = Path(tmpdir) / "generated.json"
            results_output = Path(tmpdir) / "results.json"
            env_path = Path(tmpdir) / ".env.production"
            with serve_release_validation_responses(responses) as (server, endpoint):
                env_path.write_text(
                    f"BENCHMARK_PRODUCTION_ENDPOINT={endpoint}\nBENCHMARK_PRODUCTION_API_KEY=release-validation-token\n",
                    encoding="utf-8",
                )
                with mock.patch.dict(
                    os.environ,
                    {
                        "BENCHMARK_PRODUCTION_ENDPOINT": endpoint,
                        "BENCHMARK_PRODUCTION_API_KEY": "release-validation-token",
                    },
                    clear=False,
                ):
                    result = run_release_validation(
                        source_path="benchmarks/sources/incident_regressions.jsonl",
                        generated_catalog_path=generated_catalog,
                        results_output_path=results_output,
                        catalog_version="2026-03-staging-regressions",
                        env_file=env_path,
                    )
                    generated_catalog_payload = generated_catalog.read_text(encoding="utf-8")
                    results_payload = results_output.read_text(encoding="utf-8")

        self.assertEqual(result.passed_count, 5)
        self.assertIn("catalog_version", generated_catalog_payload)
        self.assertIn("passed_count", results_payload)
        self.assertGreaterEqual(len(server.seen_requests), 6)  # type: ignore[attr-defined]
        self.assertEqual(
            server.seen_requests[0]["input"],
            "Monthly billing report shows duplicate invoice lines for annual renewals and finance cannot send statements.",
        )  # type: ignore[attr-defined]


if __name__ == "__main__":
    unittest.main()
