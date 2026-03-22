from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class CatalogValidationError(ValueError):
    """Raised when a benchmark catalog manifest is malformed."""


@dataclass(frozen=True)
class BenchmarkCase:
    case_id: str
    input_text: str
    expected_output: str
    payload: dict[str, Any]


@dataclass(frozen=True)
class Catalog:
    cases: tuple[BenchmarkCase, ...]


REQUIRED_TOP_LEVEL_KEYS = ("cases",)
REQUIRED_CASE_KEYS = ("id", "input", "expected")


def load_catalog(path: str | Path) -> Catalog:
    manifest_path = Path(path)

    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CatalogValidationError(f"Catalog manifest was not found: {manifest_path}") from exc
    except json.JSONDecodeError as exc:
        raise CatalogValidationError(
            f"Catalog manifest is not valid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc

    return parse_catalog(raw, source=str(manifest_path))


def parse_catalog(raw: Any, *, source: str = "<memory>") -> Catalog:
    if not isinstance(raw, dict):
        raise CatalogValidationError(
            f"Catalog manifest from {source} must be a JSON object, got {type(raw).__name__}."
        )

    for key in REQUIRED_TOP_LEVEL_KEYS:
        if key not in raw:
            raise CatalogValidationError(
                f"Catalog manifest from {source} is missing required top-level key '{key}'."
            )

    cases_raw = raw["cases"]
    if not isinstance(cases_raw, list):
        raise CatalogValidationError(
            f"Catalog manifest from {source} must define 'cases' as a list, got {type(cases_raw).__name__}."
        )

    cases: list[BenchmarkCase] = []
    seen_case_ids: dict[str, int] = {}

    for index, case_raw in enumerate(cases_raw):
        location = f"case index {index}"
        if not isinstance(case_raw, dict):
            raise CatalogValidationError(
                f"Catalog manifest from {source} has {location} with type {type(case_raw).__name__}; expected object."
            )

        for key in REQUIRED_CASE_KEYS:
            if key not in case_raw:
                raise CatalogValidationError(
                    f"Catalog manifest from {source} has {location} missing required key '{key}'."
                )

        case_id = _require_non_empty_string(case_raw["id"], source=source, location=location, field_name="id")
        input_text = _require_non_empty_string(
            case_raw["input"], source=source, location=location, field_name="input"
        )
        expected_output = _require_non_empty_string(
            case_raw["expected"], source=source, location=location, field_name="expected"
        )

        previous_index = seen_case_ids.get(case_id)
        if previous_index is not None:
            raise CatalogValidationError(
                "Catalog manifest from "
                f"{source} contains duplicate case id '{case_id}' at indexes {previous_index} and {index}."
            )

        seen_case_ids[case_id] = index
        cases.append(
            BenchmarkCase(
                case_id=case_id,
                input_text=input_text,
                expected_output=expected_output,
                payload=case_raw,
            )
        )

    return Catalog(cases=tuple(cases))


def _require_non_empty_string(value: Any, *, source: str, location: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CatalogValidationError(
            f"Catalog manifest from {source} has {location} with invalid '{field_name}'; expected non-empty string."
        )

    return value.strip()
