import contextlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from src.benchmark_runner import run_benchmark, write_results
from src.solver import SolverError, describe_solver, get_solver, list_solver_names


FIXTURES_DIR = Path(__file__).parent / "fixtures"
COMMAND_SOLVER = (
    f"{shlex.quote(sys.executable)} -c \"import sys; print(sys.stdin.read().strip().upper())\""
)


@contextlib.contextmanager
def serve_inference_responses(responses: dict[str, dict[str, str]]):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            content_length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(content_length).decode("utf-8"))
            self.server.seen_requests.append(payload)  # type: ignore[attr-defined]
            self.server.seen_auth_headers.append(self.headers.get("Authorization"))  # type: ignore[attr-defined]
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
    server.seen_auth_headers = []  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{server.server_port}/infer"
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()


class BenchmarkRunnerTests(unittest.TestCase):
    def test_run_benchmark_scores_valid_fixture_with_builtin_solver(self) -> None:
        result = run_benchmark(FIXTURES_DIR / "valid_catalog.json", solver_name="builtin")

        self.assertEqual(result.solver_name, "builtin")
        self.assertIn("backwards compatibility", result.solver_description)
        self.assertEqual(result.case_count, 2)
        self.assertEqual(result.passed_count, 2)
        self.assertEqual(result.failed_count, 0)
        self.assertEqual(result.score, 1.0)
        self.assertEqual(result.exact_match_rate, 1.0)
        self.assertEqual(result.normalized_match_rate, 1.0)
        self.assertEqual(result.average_similarity_score, 1.0)

    def test_run_benchmark_supports_alternate_echo_solver(self) -> None:
        result = run_benchmark(FIXTURES_DIR / "echo_catalog.json", solver_name="echo")

        self.assertEqual(result.solver_name, "echo")
        self.assertEqual(result.case_count, 2)
        self.assertEqual(result.passed_count, 2)
        self.assertEqual(result.failed_count, 0)
        self.assertEqual(result.score, 1.0)

    def test_run_benchmark_supports_command_solver(self) -> None:
        result = run_benchmark(
            FIXTURES_DIR / "command_catalog.json",
            solver_name="command",
            solver_command=COMMAND_SOLVER,
        )

        self.assertEqual(result.solver_name, "command")
        self.assertEqual(result.passed_count, 2)
        self.assertEqual(result.failed_count, 0)
        self.assertEqual(result.case_results[0].actual_output, "ALPHA")
        self.assertEqual(result.solver_config["command"], COMMAND_SOLVER)

    def test_run_benchmark_uses_production_inference_entrypoint_by_default(self) -> None:
        result = run_benchmark(
            FIXTURES_DIR / "algorithm_catalog.json",
            solver_name="algorithm",
            algorithm_version="v5",
            algorithm_mode="production",
        )

        self.assertEqual(result.solver_name, "algorithm")
        self.assertEqual(result.passed_count, 5)
        self.assertEqual(result.failed_count, 0)
        self.assertEqual(result.solver_config["algorithm_name"], "support-triage")
        self.assertEqual(result.solver_config["algorithm_version"], "v5")
        self.assertEqual(result.solver_config["mode"], "production")
        self.assertEqual(result.solver_config["router_version"], "triage-router-v4")
        self.assertEqual(result.solver_config["knowledge_base_version"], "support-service-contract-2026-03")
        self.assertEqual(result.solver_config["implementation_module"], "src.production_inference")
        self.assertEqual(result.solver_config["implementation_callable"], "predict_ticket")
        self.assertIn("config_fingerprint", result.solver_config)
        self.assertEqual(
            result.case_results[2].actual_output,
            '{"next_action": "open-billing-investigation", "priority": "sev2", "queue": "billing-ops"}',
        )
        self.assertEqual(
            result.case_results[4].actual_output,
            '{"next_action": "create-owned-follow-up", "priority": "sev4", "queue": "identity"}',
        )

    def test_run_benchmark_can_call_production_service_when_endpoint_configured(self) -> None:
        responses = {
            "Monthly billing report shows duplicate invoice lines for annual renewals and finance cannot send statements.": {
                "next_action": "open-billing-investigation",
                "priority": "sev2",
                "queue": "billing-ops",
            },
            "The revenue dashboard export is missing APAC rows after the nightly ETL sync completed late, and execs need numbers for the board deck.": {
                "next_action": "backfill-and-monitor",
                "priority": "sev1",
                "queue": "data-platform",
            },
        }
        with serve_inference_responses(responses) as (server, endpoint):
            with mock.patch.dict(
                os.environ,
                {
                    "BENCHMARK_PRODUCTION_ENDPOINT": endpoint,
                    "BENCHMARK_PRODUCTION_API_KEY": "test-token",
                },
                clear=False,
            ):
                result = run_benchmark(
                    FIXTURES_DIR / "module_algorithm_catalog.json",
                    solver_name="algorithm",
                    algorithm_version="v5",
                    algorithm_mode="production-service",
                    algorithm_module="src.production_inference",
                    algorithm_callable="predict_ticket",
                )

        self.assertEqual(result.passed_count, 2)
        self.assertEqual(len(server.seen_requests), 2)  # type: ignore[attr-defined]
        self.assertEqual(server.seen_auth_headers, ["Bearer test-token", "Bearer test-token"])  # type: ignore[attr-defined]
        self.assertEqual(server.seen_requests[0]["config"]["algorithm_version"], "v5")  # type: ignore[attr-defined]

    def test_run_benchmark_can_load_custom_algorithm_from_module(self) -> None:
        result = run_benchmark(
            FIXTURES_DIR / "custom_module_catalog.json",
            solver_name="algorithm",
            algorithm_version="v7",
            algorithm_mode="custom-module",
            algorithm_module="tests/fixtures/custom_algorithm_impl.py",
            algorithm_callable="solve",
        )

        self.assertEqual(result.solver_name, "algorithm")
        self.assertEqual(result.passed_count, 2)
        self.assertEqual(result.failed_count, 0)
        self.assertEqual(result.solver_config["implementation_module"], "tests/fixtures/custom_algorithm_impl.py")
        self.assertEqual(result.solver_config["implementation_callable"], "solve")

    def test_run_benchmark_records_failures_and_similarity(self) -> None:
        result = run_benchmark(FIXTURES_DIR / "failing_catalog.json", solver_name="builtin")

        self.assertEqual(result.case_count, 2)
        self.assertEqual(result.passed_count, 1)
        self.assertEqual(result.failed_count, 1)
        self.assertEqual(result.score, 0.5)
        self.assertEqual(result.exact_match_rate, 0.5)
        self.assertEqual(result.normalized_match_rate, 0.5)
        self.assertLess(result.average_similarity_score, 1.0)
        self.assertFalse(result.case_results[0].passed)
        self.assertEqual(result.case_results[0].actual_output, "4")
        self.assertAlmostEqual(result.case_results[0].similarity_score, 0.0)

    def test_algorithm_solver_surfaces_unsupported_production_tickets(self) -> None:
        with self.assertRaisesRegex(SolverError, "Unsupported production ticket"):
            run_benchmark(FIXTURES_DIR / "unsupported_catalog.json", solver_name="algorithm")

    def test_solver_registry_lists_available_solvers(self) -> None:
        self.assertEqual(list_solver_names(), ("algorithm", "builtin", "command", "echo"))
        self.assertIn("unchanged", describe_solver("echo"))
        self.assertIn("external command", describe_solver("command"))
        self.assertIn("python module", describe_solver("algorithm").lower())
        self.assertEqual(get_solver("echo").description, describe_solver("echo"))

    def test_write_results_persists_json_file(self) -> None:
        result = run_benchmark(
            FIXTURES_DIR / "algorithm_catalog.json",
            solver_name="algorithm",
            algorithm_version="v5",
            algorithm_mode="production",
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "results.json"
            write_results(result, output_path)
            payload = json.loads(output_path.read_text(encoding="utf-8"))

        self.assertEqual(payload["solver_name"], "algorithm")
        self.assertEqual(payload["solver_config"]["algorithm_version"], "v5")
        self.assertEqual(payload["solver_config"]["implementation_module"], "src.production_inference")
        self.assertIn("config_fingerprint", payload["solver_config"])
        self.assertEqual(payload["average_similarity_score"], 1.0)
        self.assertEqual(payload["passed_count"], 5)
        self.assertEqual(len(payload["case_results"]), 5)

    def test_cli_fails_fast_for_duplicate_case_ids(self) -> None:
        process = subprocess.run(
            [sys.executable, "-m", "src.benchmark_runner", str(FIXTURES_DIR / "duplicate_catalog.json")],
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(process.returncode, 2)
        self.assertIn("Catalog validation failed:", process.stderr)
        self.assertIn("duplicate case id 'case-1'", process.stderr)

    def test_cli_reports_success_for_valid_catalog(self) -> None:
        process = subprocess.run(
            [
                sys.executable,
                "-m",
                "src.benchmark_runner",
                str(FIXTURES_DIR / "valid_catalog.json"),
                "--solver",
                "builtin",
            ],
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(process.returncode, 0)
        self.assertIn("using solver 'builtin'", process.stdout)
        self.assertIn("2/2 passed (100%)", process.stdout)
        self.assertIn("exact-match 100%", process.stdout)
        self.assertIn("normalized-match 100%", process.stdout)
        self.assertIn("avg-similarity 1.00", process.stdout)

    def test_cli_can_emit_json_results(self) -> None:
        process = subprocess.run(
            [
                sys.executable,
                "-m",
                "src.benchmark_runner",
                str(FIXTURES_DIR / "echo_catalog.json"),
                "--solver",
                "echo",
                "--format",
                "json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(process.returncode, 0)
        payload = json.loads(process.stdout)
        self.assertEqual(payload["solver_name"], "echo")
        self.assertEqual(payload["passed_count"], 2)
        self.assertEqual(payload["failed_count"], 0)
        self.assertEqual(len(payload["case_results"]), 2)

    def test_cli_can_run_in_repo_algorithm_and_write_results(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "algorithm-results.json"
            process = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.benchmark_runner",
                    str(FIXTURES_DIR / "algorithm_catalog.json"),
                    "--solver",
                    "algorithm",
                    "--algorithm-version",
                    "v5",
                    "--algorithm-mode",
                    "production",
                    "--results-output",
                    str(output_path),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            payload = json.loads(output_path.read_text(encoding="utf-8"))

        self.assertEqual(process.returncode, 0)
        self.assertIn("using solver 'algorithm'", process.stdout)
        self.assertEqual(payload["solver_name"], "algorithm")
        self.assertEqual(payload["solver_config"]["algorithm_version"], "v5")
        self.assertEqual(payload["solver_config"]["mode"], "production")
        self.assertEqual(payload["solver_config"]["implementation_module"], "src.production_inference")
        self.assertIn("config_fingerprint", payload["solver_config"])

    def test_cli_can_run_explicit_production_module_and_write_results(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "module-algorithm-results.json"
            process = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.benchmark_runner",
                    str(FIXTURES_DIR / "module_algorithm_catalog.json"),
                    "--solver",
                    "algorithm",
                    "--algorithm-version",
                    "v5",
                    "--algorithm-mode",
                    "production-module",
                    "--algorithm-module",
                    "src.production_inference",
                    "--algorithm-callable",
                    "predict_ticket",
                    "--results-output",
                    str(output_path),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            payload = json.loads(output_path.read_text(encoding="utf-8"))

        self.assertEqual(process.returncode, 0)
        self.assertEqual(payload["solver_name"], "algorithm")
        self.assertEqual(payload["solver_config"]["implementation_module"], "src.production_inference")
        self.assertEqual(payload["solver_config"]["implementation_callable"], "predict_ticket")

    def test_cli_can_run_custom_module_algorithm_and_write_results(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            output_path = Path(tmpdir) / "custom-module-results.json"
            process = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.benchmark_runner",
                    str(FIXTURES_DIR / "custom_module_catalog.json"),
                    "--solver",
                    "algorithm",
                    "--algorithm-version",
                    "v10",
                    "--algorithm-mode",
                    "custom-module",
                    "--algorithm-module",
                    "tests/fixtures/custom_algorithm_impl.py",
                    "--algorithm-callable",
                    "solve",
                    "--results-output",
                    str(output_path),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            payload = json.loads(output_path.read_text(encoding="utf-8"))

        self.assertEqual(process.returncode, 0)
        self.assertEqual(payload["solver_name"], "algorithm")
        self.assertEqual(payload["solver_config"]["implementation_module"], "tests/fixtures/custom_algorithm_impl.py")
        self.assertEqual(payload["solver_config"]["algorithm_version"], "v10")

    def test_cli_returns_one_when_a_case_fails(self) -> None:
        process = subprocess.run(
            [sys.executable, "-m", "src.benchmark_runner", str(FIXTURES_DIR / "failing_catalog.json")],
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(process.returncode, 1)
        self.assertIn("1/2 passed (50%)", process.stdout)
        self.assertIn("[FAIL] case-1", process.stdout)

    def test_cli_returns_three_when_algorithm_solver_cannot_route_ticket(self) -> None:
        process = subprocess.run(
            [
                sys.executable,
                "-m",
                "src.benchmark_runner",
                str(FIXTURES_DIR / "unsupported_catalog.json"),
                "--solver",
                "algorithm",
            ],
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(process.returncode, 3)
        self.assertIn("Benchmark execution failed:", process.stderr)
        self.assertIn("Unsupported production ticket", process.stderr)

    def test_cli_returns_three_when_algorithm_solver_receives_solver_command(self) -> None:
        process = subprocess.run(
            [
                sys.executable,
                "-m",
                "src.benchmark_runner",
                str(FIXTURES_DIR / "algorithm_catalog.json"),
                "--solver",
                "algorithm",
                "--solver-command",
                COMMAND_SOLVER,
            ],
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(process.returncode, 3)
        self.assertIn("does not accept --solver-command", process.stderr)


if __name__ == "__main__":
    unittest.main()
