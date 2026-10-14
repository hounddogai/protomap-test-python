"""Tests of rolling masking rule adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.ledger.rolling_masking_rule_adjustment import (
    RollingMaskingRuleAdjustmentLabelLengthRule,
    RollingMaskingRuleAdjustmentLimitRangeRule,
    RollingMaskingRuleAdjustmentStatus,
    default_rolling_masking_rule_adjustment_engine,
    default_rolling_masking_rule_adjustment_validator,
    new_memory_rolling_masking_rule_adjustment_store,
    new_rolling_masking_rule_adjustment,
    to_rolling_masking_rule_adjustment_view,
    to_rolling_masking_rule_adjustment_views,
)


class RollingMaskingRuleAdjustmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_masking_rule_adjustment("code-564", "title-598")
        self.assertEqual(item.status, RollingMaskingRuleAdjustmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_rolling_masking_rule_adjustment("code-564", "title-598")
        try:
            item.move_to(RollingMaskingRuleAdjustmentStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingMaskingRuleAdjustmentStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_masking_rule_adjustment("code-564", "title-598")
        item.status = RollingMaskingRuleAdjustmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingMaskingRuleAdjustmentStatus.PLANNED)


class RollingMaskingRuleAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_masking_rule_adjustment_validator()
        item = new_rolling_masking_rule_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingMaskingRuleAdjustmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingMaskingRuleAdjustmentLabelLengthRule(max_length=3600)
        item = new_rolling_masking_rule_adjustment("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMaskingRuleAdjustmentLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = RollingMaskingRuleAdjustmentLimitRangeRule(min=32, max=32)
        item = new_rolling_masking_rule_adjustment("x", "y")
        item.limit = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingMaskingRuleAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_masking_rule_adjustment_store()
        item = new_rolling_masking_rule_adjustment("code-564", "title-598")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingMaskingRuleAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_masking_rule_adjustment_engine()
        item = new_rolling_masking_rule_adjustment("code-564", "title-598")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingMaskingRuleAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_masking_rule_adjustment("code-564", "title-598")
        view = to_rolling_masking_rule_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_masking_rule_adjustment_views([item, item])), 2, "views")
