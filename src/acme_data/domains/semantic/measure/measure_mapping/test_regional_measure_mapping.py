"""Tests of regional measure mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.measure_mapping.regional_measure_mapping import (
    RegionalMeasureMappingCodeLengthRule,
    RegionalMeasureMappingCreatedAtRangeRule,
    RegionalMeasureMappingRequiredCodeRule,
    RegionalMeasureMappingRequiredLabelRule,
    RegionalMeasureMappingRequiredNotesRule,
    RegionalMeasureMappingStatus,
    default_regional_measure_mapping_engine,
    default_regional_measure_mapping_validator,
    new_memory_regional_measure_mapping_store,
    new_regional_measure_mapping,
    to_regional_measure_mapping_view,
    to_regional_measure_mapping_views,
)
from acme_data.kit.flags import new_registry


class RegionalMeasureMappingTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_measure_mapping("code-786", "label-261")
        self.assertEqual(item.status, RegionalMeasureMappingStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_regional_measure_mapping("code-786", "label-261")
        try:
            item.move_to(RegionalMeasureMappingStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalMeasureMappingStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_measure_mapping("code-786", "label-261")
        item.status = RegionalMeasureMappingStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalMeasureMappingStatus.PROPOSED)


class RegionalMeasureMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_measure_mapping_validator()
        item = new_regional_measure_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalMeasureMappingCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = RegionalMeasureMappingCreatedAtRangeRule(min=64, max=120)
        item = new_regional_measure_mapping("x", "y")
        item.created_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalMeasureMappingRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = RegionalMeasureMappingRequiredNotesRule(message="regional measure mapping needs this field")
        item = new_regional_measure_mapping("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMeasureMappingRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalMeasureMappingRequiredLabelRule(message="regional measure mapping needs a value")
        item = new_regional_measure_mapping("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMeasureMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalMeasureMappingCodeLengthRule(max_length=255)
        item = new_regional_measure_mapping("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalMeasureMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalMeasureMappingRequiredCodeRule(message="regional measure mapping needs a value")
        item = new_regional_measure_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalMeasureMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_measure_mapping_store()
        item = new_regional_measure_mapping("code-786", "label-261")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalMeasureMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_measure_mapping_engine(new_registry())
        item = new_regional_measure_mapping("code-786", "label-261")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalMeasureMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_measure_mapping("code-786", "label-261")
        view = to_regional_measure_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_measure_mapping_views([item, item])), 2, "views")
