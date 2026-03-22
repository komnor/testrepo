from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from src.algorithm import AlgorithmConfig


QUEUE_SIGNAL_WEIGHTS: Final = {
    "platform-oncall": {
        "checkout": 4,
        "api": 3,
        "500": 4,
        "deploy": 4,
        "release": 4,
        "latency": 3,
        "database": 3,
        "timeout": 3,
    },
    "identity": {
        "login": 4,
        "sso": 5,
        "mfa": 5,
        "password": 4,
        "token": 4,
        "auth": 4,
        "authentication": 4,
        "idp": 5,
    },
    "billing-ops": {
        "invoice": 5,
        "billing": 5,
        "refund": 4,
        "charge": 4,
        "renewal": 3,
        "statement": 3,
        "receipt": 3,
        "tax": 2,
    },
    "data-platform": {
        "export": 5,
        "etl": 5,
        "sync": 4,
        "dashboard": 4,
        "warehouse": 4,
        "report": 3,
        "rows": 2,
        "csv": 3,
    },
}

SEVERITY_SIGNAL_WEIGHTS: Final = {
    "sev1": {
        "all customers": 5,
        "multiple enterprise customers": 5,
        "blocked from purchasing": 5,
        "security breach": 5,
        "potential breach": 5,
        "data loss": 5,
        "no workaround": 4,
        "outage": 4,
    },
    "sev2": {
        "cannot send statements": 4,
        "board deck": 4,
        "execs need": 4,
        "degraded": 3,
        "intermittent": 3,
        "vip customer": 3,
        "revenue": 3,
    },
    "sev4": {
        "feature request": -4,
        "documentation tweak": -4,
        "copy": -3,
        "cosmetic": -3,
        "help-center": -2,
    },
}


@dataclass(frozen=True)
class TriageDecision:
    priority: str
    queue: str
    next_action: str

    def to_json(self) -> str:
        return json.dumps(
            {
                "next_action": self.next_action,
                "priority": self.priority,
                "queue": self.queue,
            },
            sort_keys=True,
        )


@dataclass(frozen=True)
class TicketSignals:
    normalized_text: str
    queue_scores: dict[str, int]
    severity_score: int


class SupportTriageModel:
    def __init__(self, config: AlgorithmConfig, error_type: type[Exception]) -> None:
        self.config = config
        self._error_type = error_type

    def solve(self, input_text: str) -> str:
        return self.predict(input_text).to_json()

    def predict(self, input_text: str) -> TriageDecision:
        signals = self._extract_signals(input_text)
        queue = self._select_queue(signals)
        priority = self._select_priority(signals, queue=queue)
        next_action = self._select_next_action(signals, queue=queue, priority=priority)
        return TriageDecision(priority=priority, queue=queue, next_action=next_action)

    def _extract_signals(self, input_text: str) -> TicketSignals:
        normalized_text = self._normalize_input(input_text)
        queue_scores = {
            queue: sum(weight for signal, weight in signal_weights.items() if signal in normalized_text)
            for queue, signal_weights in QUEUE_SIGNAL_WEIGHTS.items()
        }
        severity_score = sum(
            weight
            for severity_weights in SEVERITY_SIGNAL_WEIGHTS.values()
            for signal, weight in severity_weights.items()
            if signal in normalized_text
        )
        return TicketSignals(
            normalized_text=normalized_text,
            queue_scores=queue_scores,
            severity_score=severity_score,
        )

    def _normalize_input(self, input_text: str) -> str:
        value = input_text.strip() if self.config.normalize_whitespace else input_text
        normalized = re.sub(r"\s+", " ", value)
        return normalized.casefold() if self.config.normalize_case else normalized

    def _select_queue(self, signals: TicketSignals) -> str:
        queue, score = max(signals.queue_scores.items(), key=lambda item: (item[1], item[0]))
        if score > 0:
            return queue
        if self.config.fallback_strategy == "echo":
            return "customer-support"
        raise self._error_type(f"Unsupported production ticket: {signals.normalized_text}")

    def _select_priority(self, signals: TicketSignals, *, queue: str) -> str:
        score = signals.severity_score
        if queue == "platform-oncall":
            score += 1
        if queue == "identity" and any(word in signals.normalized_text for word in ("breach", "compromised", "suspicious")):
            score += 4
        if queue == "billing-ops" and "cannot send statements" in signals.normalized_text:
            score += 1
        if queue == "data-platform" and any(word in signals.normalized_text for word in ("board deck", "execs need")):
            score += 1
        if score >= 8:
            return "sev1"
        if score >= 4:
            return "sev2"
        if score <= -3:
            return "sev4"
        return "sev3"

    def _select_next_action(self, signals: TicketSignals, *, queue: str, priority: str) -> str:
        text = signals.normalized_text
        if queue == "platform-oncall" and any(word in text for word in ("deploy", "release", "rollback")):
            return "rollback-latest-deploy"
        if queue == "identity" and any(word in text for word in ("breach", "compromised", "suspicious")):
            return "revoke-sessions-and-page-identity"
        if queue == "billing-ops":
            return "open-billing-investigation"
        if queue == "data-platform":
            return "backfill-and-monitor"
        if priority == "sev1":
            return "page-primary-oncall"
        return "create-owned-follow-up"
