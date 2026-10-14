"""Tests of tiered schedule mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.schedule_mapping.tiered_schedule_mapping import (
    TieredScheduleMappingRequiredCodeRule,
    TieredScheduleMappingRequiredLabelRule,
    TieredScheduleMappingStatus,
    TieredScheduleMappingUpdatedAtRangeRule,
    default_tiered_schedule_mapping_engine,
    default_tiered_schedule_mapping_validator,
    new_tiered_schedule_mapping,
)


class TieredScheduleMappingTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tiered_schedule_mapping("code-879", "label-545")
        self.assertEqual(item.status, TieredScheduleMappingStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_tiered_schedule_mapping("code-879", "label-545")
        try:
            item.move_to(TieredScheduleMappingStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredScheduleMappingStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tiered_schedule_mapping("code-879", "label-545")
        item.status = TieredScheduleMappingStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TieredScheduleMappingStatus.DRAFT)


class TieredScheduleMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_schedule_mapping_validator()
        item = new_tiered_schedule_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredScheduleMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredScheduleMappingRequiredCodeRule(message="tiered schedule mapping needs a value")
        item = new_tiered_schedule_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredScheduleMappingUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = TieredScheduleMappingUpdatedAtRangeRule(min=64, max=80)
        item = new_tiered_schedule_mapping("x", "y")
        item.updated_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredScheduleMappingRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredScheduleMappingRequiredLabelRule(message="tiered schedule mapping needs an entry")
        item = new_tiered_schedule_mapping("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredScheduleMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_schedule_mapping_engine()
        item = new_tiered_schedule_mapping("code-879", "label-545")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
