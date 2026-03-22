import json
import tempfile
import unittest
from pathlib import Path

from src.catalog import CatalogValidationError, load_catalog, parse_catalog


class ParseCatalogTests(unittest.TestCase):
    def test_parse_catalog_accepts_valid_manifest(self) -> None:
        catalog = parse_catalog(
            {
                "cases": [
                    {"id": "case-1", "input": "First", "expected": "One"},
                    {"id": "case-2", "input": "Second", "expected": "Two"},
                ]
            },
            source="unit-test",
        )

        self.assertEqual([case.case_id for case in catalog.cases], ["case-1", "case-2"])
        self.assertEqual(catalog.cases[0].input_text, "First")
        self.assertEqual(catalog.cases[0].expected_output, "One")

    def test_parse_catalog_rejects_missing_top_level_cases(self) -> None:
        with self.assertRaisesRegex(CatalogValidationError, "missing required top-level key 'cases'"):
            parse_catalog({}, source="unit-test")

    def test_parse_catalog_rejects_non_list_cases(self) -> None:
        with self.assertRaisesRegex(CatalogValidationError, "must define 'cases' as a list"):
            parse_catalog({"cases": {}}, source="unit-test")

    def test_parse_catalog_rejects_case_without_expected(self) -> None:
        with self.assertRaisesRegex(CatalogValidationError, "missing required key 'expected'"):
            parse_catalog({"cases": [{"id": "case-1", "input": "prompt only"}]}, source="unit-test")

    def test_parse_catalog_rejects_blank_case_id(self) -> None:
        with self.assertRaisesRegex(CatalogValidationError, "invalid 'id'; expected non-empty string"):
            parse_catalog({"cases": [{"id": "   ", "input": "x", "expected": "y"}]}, source="unit-test")

    def test_parse_catalog_rejects_blank_input(self) -> None:
        with self.assertRaisesRegex(CatalogValidationError, "invalid 'input'; expected non-empty string"):
            parse_catalog({"cases": [{"id": "case-1", "input": " ", "expected": "y"}]}, source="unit-test")

    def test_parse_catalog_rejects_duplicate_case_id(self) -> None:
        with self.assertRaisesRegex(CatalogValidationError, "duplicate case id 'case-1' at indexes 0 and 1"):
            parse_catalog(
                {
                    "cases": [
                        {"id": "case-1", "input": "first", "expected": "A"},
                        {"id": "case-1", "input": "duplicate", "expected": "B"},
                    ]
                },
                source="unit-test",
            )


class LoadCatalogTests(unittest.TestCase):
    def test_load_catalog_rejects_invalid_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "catalog.json"
            path.write_text('{"cases": [}', encoding="utf-8")

            with self.assertRaisesRegex(CatalogValidationError, "Catalog manifest is not valid JSON"):
                load_catalog(path)

    def test_load_catalog_reads_manifest_from_disk(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "catalog.json"
            path.write_text(
                json.dumps({"cases": [{"id": "case-1", "input": "hello", "expected": "world"}]}),
                encoding="utf-8",
            )

            catalog = load_catalog(path)

            self.assertEqual(len(catalog.cases), 1)
            self.assertEqual(catalog.cases[0].case_id, "case-1")
            self.assertEqual(catalog.cases[0].input_text, "hello")
            self.assertEqual(catalog.cases[0].expected_output, "world")


if __name__ == "__main__":
    unittest.main()
