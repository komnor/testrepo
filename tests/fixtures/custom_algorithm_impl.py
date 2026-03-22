from __future__ import annotations

import json


def solve(input_text: str, config) -> str:
    value = input_text.strip().casefold()
    if "invoice" in value or "billing" in value:
        return json.dumps(
            {"next_action": "open-billing-investigation", "priority": "sev3", "queue": "billing-ops"},
            sort_keys=True,
        )
    if "export" in value or "etl" in value or "sync" in value:
        return json.dumps(
            {"next_action": "backfill-and-monitor", "priority": "sev3", "queue": "data-platform"},
            sort_keys=True,
        )
    raise ValueError(f"unsupported custom prompt for {config.algorithm_name}: {input_text}")
