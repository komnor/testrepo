from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from src.catalog import CatalogValidationError, parse_catalog


REQUIRED_SOURCE_FIELDS = ("id", "input", "expected")


def load_source_records(path: str | Path) -> list[dict[str, Any]]:
    source_path = Path(path)
    try:
        lines = source_path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError as exc:
        raise CatalogValidationError(f"Source incident file was not found: {source_path}") from exc

    records: list[dict[str, Any]] = []
    for line_number, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped:
            continue
        try:
            record = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise CatalogValidationError(
                f"Source incident file {source_path} has invalid JSON on line {line_number}: {exc.msg}"
            ) from exc
        if not isinstance(record, dict):
            raise CatalogValidationError(
                f"Source incident file {source_path} line {line_number} must be a JSON object."
            )
        for field in REQUIRED_SOURCE_FIELDS:
            value = record.get(field)
            if not isinstance(value, str) or not value.strip():
                raise CatalogValidationError(
                    f"Source incident file {source_path} line {line_number} is missing required non-empty field '{field}'."
                )
            record[field] = value.strip()
        records.append(record)
    return records


def build_exported_catalog(
    records: list[dict[str, Any]],
    *,
    catalog_version: str,
    generated_from: str,
) -> dict[str, Any]:
    payload = {
        "catalog_version": catalog_version,
        "generated_from": generated_from,
        "cases": records,
    }
    parse_catalog(payload, source=generated_from)
    return payload


def export_catalog(
    source_path: str | Path,
    output_path: str | Path,
    *,
    catalog_version: str,
) -> dict[str, Any]:
    records = load_source_records(source_path)
    payload = build_exported_catalog(
        records,
        catalog_version=catalog_version,
        generated_from=str(source_path),
    )
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return payload


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="catalog-export",
        description="Export incident/regression JSONL records into a versioned benchmark catalog.",
    )
    parser.add_argument("source", help="Path to a JSONL file containing incident/regression records.")
    parser.add_argument("output", help="Path to the generated benchmark catalog JSON file.")
    parser.add_argument("--catalog-version", required=True, help="Version label recorded in the exported catalog.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        export_catalog(args.source, args.output, catalog_version=args.catalog_version)
    except CatalogValidationError as exc:
        print(f"Catalog export failed: {exc}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
