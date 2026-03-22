from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from src.support_triage import SupportTriageModel

if TYPE_CHECKING:
    from src.algorithm import AlgorithmConfig


SERVICE_ENDPOINT_ENV = "BENCHMARK_PRODUCTION_ENDPOINT"
SERVICE_API_KEY_ENV = "BENCHMARK_PRODUCTION_API_KEY"
SERVICE_TIMEOUT_ENV = "BENCHMARK_PRODUCTION_TIMEOUT_SECONDS"
DEFAULT_HEALTHCHECK_INPUT = (
    "Monthly billing report shows duplicate invoice lines for annual renewals and finance cannot send statements."
)


@dataclass(frozen=True)
class ProductionServiceSettings:
    endpoint: str | None
    api_key: str | None
    timeout_seconds: float = 5.0

    @classmethod
    def from_env(cls) -> "ProductionServiceSettings":
        timeout_raw = os.getenv(SERVICE_TIMEOUT_ENV)
        timeout_seconds = float(timeout_raw) if timeout_raw else 5.0
        return cls(
            endpoint=os.getenv(SERVICE_ENDPOINT_ENV),
            api_key=os.getenv(SERVICE_API_KEY_ENV),
            timeout_seconds=timeout_seconds,
        )


class ProductionInferenceService:
    def __init__(
        self,
        config: AlgorithmConfig,
        error_type: type[Exception] = ValueError,
        settings: ProductionServiceSettings | None = None,
    ) -> None:
        self._config = config
        self._error_type = error_type
        self._settings = settings or ProductionServiceSettings.from_env()
        self._fallback_model = SupportTriageModel(config, error_type)

    def solve(self, input_text: str) -> str:
        if self._settings.endpoint:
            return self._call_service(input_text)
        return self._fallback_model.solve(input_text)

    def _call_service(self, input_text: str) -> str:
        payload = json.dumps(
            {
                "input": input_text,
                "config": {
                    "algorithm_name": self._config.algorithm_name,
                    "algorithm_version": self._config.algorithm_version,
                    "mode": self._config.mode,
                    "router_version": self._config.router_version,
                    "knowledge_base_version": self._config.knowledge_base_version,
                },
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            self._settings.endpoint,
            data=payload,
            headers=self._build_headers(),
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self._settings.timeout_seconds) as response:
                response_payload = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise self._error_type(f"Production inference service call failed: {exc}") from exc
        return _canonicalize_service_response(response_payload, error_type=self._error_type)

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "benchmark-runner/production-inference",
        }
        if self._settings.api_key:
            headers["Authorization"] = f"Bearer {self._settings.api_key}"
        return headers


def _canonicalize_service_response(response_payload: Any, *, error_type: type[Exception]) -> str:
    decision = response_payload.get("decision", response_payload) if isinstance(response_payload, dict) else None
    if not isinstance(decision, dict):
        raise error_type("Production inference service returned an invalid decision payload.")

    priority = decision.get("priority")
    queue = decision.get("queue")
    next_action = decision.get("next_action")
    if not all(isinstance(value, str) and value for value in (priority, queue, next_action)):
        raise error_type("Production inference service decision is missing required string fields.")

    return json.dumps(
        {
            "next_action": next_action,
            "priority": priority,
            "queue": queue,
        },
        sort_keys=True,
    )


def predict_ticket(input_text: str, config: AlgorithmConfig) -> str:
    from src.algorithm import AlgorithmError

    return ProductionInferenceService(config, error_type=AlgorithmError).solve(input_text)


def healthcheck(
    *,
    input_text: str = DEFAULT_HEALTHCHECK_INPUT,
    config: AlgorithmConfig | None = None,
    settings: ProductionServiceSettings | None = None,
) -> str:
    from src.algorithm import AlgorithmConfig, AlgorithmError

    service = ProductionInferenceService(config or AlgorithmConfig(), error_type=AlgorithmError, settings=settings)
    if not service._settings.endpoint:
        raise AlgorithmError(
            f"Set {SERVICE_ENDPOINT_ENV} to run the production inference healthcheck against a real service."
        )
    return service.solve(input_text)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="production-inference",
        description="Validate the configured production inference service endpoint.",
    )
    parser.add_argument(
        "--healthcheck-input",
        default=DEFAULT_HEALTHCHECK_INPUT,
        help="Sample input sent to the configured production inference endpoint.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    from src.algorithm import AlgorithmError

    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        print(healthcheck(input_text=args.healthcheck_input))
    except AlgorithmError as exc:
        print(f"Production inference healthcheck failed: {exc}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
