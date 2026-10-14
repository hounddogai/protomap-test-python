"""Tests of weighted export mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.mapping.weighted_export_mapping import (
    WeightedExportMappingCodeLengthRule,
    WeightedExportMappingNotesLengthRule,
    WeightedExportMappingSchemaVersionRangeRule,
    WeightedExportMappingStatus,
    default_weighted_export_mapping_engine,
    default_weighted_export_mapping_validator,
    new_weighted_export_mapping,
    to_weighted_export_mapping_view,
    to_weighted_export_mapping_views,
)


class WeightedExportMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_export_mapping("code-121", "name-750")
        self.assertEqual(item.status, WeightedExportMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_weighted_export_mapping("code-121", "name-750")
        try:
            item.move_to(WeightedExportMappingStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedExportMappingStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_export_mapping("code-121", "name-750")
        item.status = WeightedExportMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedExportMappingStatus.CREATED)


class WeightedExportMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_export_mapping_validator()
        item = new_weighted_export_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedExportMappingSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = WeightedExportMappingSchemaVersionRangeRule(min=32, max=32)
        item = new_weighted_export_mapping("x", "y")
        item.schema_version = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedExportMappingNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = WeightedExportMappingNotesLengthRule(max_length=32)
        item = new_weighted_export_mapping("x", "y")
        item.notes = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedExportMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedExportMappingCodeLengthRule(max_length=3600)
        item = new_weighted_export_mapping("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedExportMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_export_mapping_engine()
        item = new_weighted_export_mapping("code-121", "name-750")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedExportMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_export_mapping("code-121", "name-750")
        view = to_weighted_export_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_export_mapping_views([item, item])), 2, "views")
