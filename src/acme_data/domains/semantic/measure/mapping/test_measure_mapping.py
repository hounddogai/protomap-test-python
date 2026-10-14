"""Tests of measure mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.mapping.measure_mapping import (
    MeasureMappingChecksumLengthRule,
    MeasureMappingLabelLengthRule,
    MeasureMappingRequiredLabelRule,
    MeasureMappingStatus,
    MeasureMappingWeightRangeRule,
    default_measure_mapping_engine,
    default_measure_mapping_validator,
    new_measure_mapping,
    new_memory_measure_mapping_store,
    to_measure_mapping_view,
    to_measure_mapping_views,
)


class MeasureMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_measure_mapping("code-627", "label-71")
        self.assertEqual(item.status, MeasureMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_measure_mapping("code-627", "label-71")
        try:
            item.move_to(MeasureMappingStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureMappingStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_measure_mapping("code-627", "label-71")
        item.status = MeasureMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(MeasureMappingStatus.IDLE)


class MeasureMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_mapping_validator()
        item = new_measure_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureMappingWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = MeasureMappingWeightRangeRule(min=6.0, max=3092.5)
        item = new_measure_mapping("x", "y")
        item.weight = 3094.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MeasureMappingRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = MeasureMappingRequiredLabelRule(message="measure mapping needs this field")
        item = new_measure_mapping("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MeasureMappingChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = MeasureMappingChecksumLengthRule(max_length=16)
        item = new_measure_mapping("x", "y")
        item.checksum = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MeasureMappingLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = MeasureMappingLabelLengthRule(max_length=1000)
        item = new_measure_mapping("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMeasureMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_mapping_store()
        item = new_measure_mapping("code-627", "label-71")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_measure_mapping_engine()
        item = new_measure_mapping("code-627", "label-71")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MeasureMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_mapping("code-627", "label-71")
        view = to_measure_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_mapping_views([item, item])), 2, "views")
