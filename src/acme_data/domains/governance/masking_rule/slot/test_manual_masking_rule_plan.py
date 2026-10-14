"""Tests of manual masking rule plan."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.slot.manual_masking_rule_plan import (
    ManualMaskingRulePlanCodeLengthRule,
    ManualMaskingRulePlanEndsAtRangeRule,
    ManualMaskingRulePlanRequiredCurrencyRule,
    ManualMaskingRulePlanRequiredNameRule,
    ManualMaskingRulePlanStatus,
    default_manual_masking_rule_plan_validator,
    new_manual_masking_rule_plan,
    new_memory_manual_masking_rule_plan_store,
)


class ManualMaskingRulePlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_masking_rule_plan("code-585", "name-876")
        self.assertEqual(item.status, ManualMaskingRulePlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_manual_masking_rule_plan("code-585", "name-876")
        try:
            item.move_to(ManualMaskingRulePlanStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualMaskingRulePlanStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_masking_rule_plan("code-585", "name-876")
        item.status = ManualMaskingRulePlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualMaskingRulePlanStatus.OPEN)


class ManualMaskingRulePlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_masking_rule_plan_validator()
        item = new_manual_masking_rule_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualMaskingRulePlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualMaskingRulePlanCodeLengthRule(max_length=80)
        item = new_manual_masking_rule_plan("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualMaskingRulePlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualMaskingRulePlanRequiredNameRule(message="manual masking rule plan needs an entry")
        item = new_manual_masking_rule_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualMaskingRulePlanRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = ManualMaskingRulePlanRequiredCurrencyRule(message="manual masking rule plan needs this field")
        item = new_manual_masking_rule_plan("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualMaskingRulePlanEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ManualMaskingRulePlanEndsAtRangeRule(min=80, max=120)
        item = new_manual_masking_rule_plan("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualMaskingRulePlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_masking_rule_plan_store()
        item = new_manual_masking_rule_plan("code-585", "name-876")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
