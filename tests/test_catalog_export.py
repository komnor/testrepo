import contextlib
import json
import os
import threading
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from src.catalog import load_catalog
from src.catalog_export import build_exported_catalog, export_catalog, load_source_records
from src.production_inference import healthcheck


@contextlib.contextmanager
def serve_healthcheck_response(decision: dict[str, str]):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            content_length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(content_length).decode("utf-8"))
            self.server.seen_requests.append(payload)  # type: ignore[attr-defined]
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


class CatalogExportTests(unittest.TestCase):
    def test_load_source_records_reads_jsonl(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "source.jsonl"
            path.write_text(
                "\n".join(
                    [
                        json.dumps(
                            {
                                "id": "case-1",
                                "input": "alpha",
                                "expected": "A",
                                "source": "postmortem",
                            }
                        ),
                        json.dumps(
                            {
                                "id": "case-2",
                                "input": "beta",
                                "expected": "B",
                                "source": "regression",
                            }
                        ),
                    ]
                ),
                encoding="utf-8",
            )

            records = load_source_records(path)

        self.assertEqual([record["id"] for record in records], ["case-1", "case-2"])
        self.assertEqual(records[0]["source"], "postmortem")

    def test_export_catalog_writes_versioned_catalog_that_loads(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            source_path = Path(tmpdir) / "source.jsonl"
            output_path = Path(tmpdir) / "generated" / "catalog.json"
            source_path.write_text(
                json.dumps(
                    {
                        "id": "case-1",
                        "input": "alpha",
                        "expected": "A",
                        "source": "postmortem",
                        "incident_id": "pm-1",
                    }
                ),
                encoding="utf-8",
            )

            payload = export_catalog(
                source_path,
                output_path,
                catalog_version="2026-03-regressions",
            )
            catalog = load_catalog(output_path)

        self.assertEqual(payload["catalog_version"], "2026-03-regressions")
        self.assertEqual(payload["generated_from"], str(source_path))
        self.assertEqual(len(catalog.cases), 1)
        self.assertEqual(catalog.cases[0].payload["incident_id"], "pm-1")

    def test_build_exported_catalog_preserves_metadata_fields(self) -> None:
        payload = build_exported_catalog(
            [
                {
                    "id": "case-1",
                    "input": "alpha",
                    "expected": "A",
                    "source": "customer-escalation",
                    "regression_class": "false-negative",
                }
            ],
            catalog_version="v-test",
            generated_from="unit-test",
        )

        self.assertEqual(payload["catalog_version"], "v-test")
        self.assertEqual(payload["cases"][0]["regression_class"], "false-negative")


class ProductionHealthcheckTests(unittest.TestCase):
    def test_healthcheck_calls_configured_endpoint(self) -> None:
        decision = {
            "next_action": "open-billing-investigation",
            "priority": "sev2",
            "queue": "billing-ops",
        }
        with serve_healthcheck_response(decision) as (server, endpoint):
            with mock.patch.dict(
                os.environ,
                {
                    "BENCHMARK_PRODUCTION_ENDPOINT": endpoint,
                    "BENCHMARK_PRODUCTION_API_KEY": "healthcheck-token",
                },
                clear=False,
            ):
                output = healthcheck()

        self.assertEqual(output, json.dumps(decision, sort_keys=True))
        self.assertEqual(server.seen_requests[0]["config"]["algorithm_name"], "support-triage")  # type: ignore[attr-defined]


if __name__ == "__main__":
    unittest.main()
