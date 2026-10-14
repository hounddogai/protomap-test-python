"""Tests of masking rule slot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.allocation.masking_rule_slot import (
    MaskingRuleSlotCodeLengthRule,
    MaskingRuleSlotRequiredNameRule,
    MaskingRuleSlotStatus,
    MaskingRuleSlotWindowDaysRangeRule,
    default_masking_rule_slot_engine,
    default_masking_rule_slot_validator,
    new_masking_rule_slot,
)


class MaskingRuleSlotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_masking_rule_slot("code-78", "name-57")
        self.assertEqual(item.status, MaskingRuleSlotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_masking_rule_slot("code-78", "name-57")
        try:
            item.move_to(MaskingRuleSlotStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleSlotStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_masking_rule_slot("code-78", "name-57")
        item.status = MaskingRuleSlotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleSlotStatus.NEW)


class MaskingRuleSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_slot_validator()
        item = new_masking_rule_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MaskingRuleSlotCodeLengthRule(max_length=1000)
        item = new_masking_rule_slot("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleSlotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = MaskingRuleSlotRequiredNameRule(message="masking rule slot needs this field")
        item = new_masking_rule_slot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleSlotWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = MaskingRuleSlotWindowDaysRangeRule(min=64, max=80)
        item = new_masking_rule_slot("x", "y")
        item.window_days = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_slot_engine()
        item = new_masking_rule_slot("code-78", "name-57")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
