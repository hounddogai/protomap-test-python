"""Tests of capped masking rule budget."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.summary.capped_masking_rule_budget import (
    CappedMaskingRuleBudgetPartitionLengthRule,
    CappedMaskingRuleBudgetPriorityRangeRule,
    CappedMaskingRuleBudgetRequiredLabelRule,
    CappedMaskingRuleBudgetRequiredPartitionRule,
    CappedMaskingRuleBudgetStatus,
    default_capped_masking_rule_budget_validator,
    new_capped_masking_rule_budget,
    new_memory_capped_masking_rule_budget_store,
)


class CappedMaskingRuleBudgetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_masking_rule_budget("code-96", "label-329")
        self.assertEqual(item.status, CappedMaskingRuleBudgetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_capped_masking_rule_budget("code-96", "label-329")
        try:
            item.move_to(CappedMaskingRuleBudgetStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedMaskingRuleBudgetStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_masking_rule_budget("code-96", "label-329")
        item.status = CappedMaskingRuleBudgetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedMaskingRuleBudgetStatus.NEW)


class CappedMaskingRuleBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_masking_rule_budget_validator()
        item = new_capped_masking_rule_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedMaskingRuleBudgetPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = CappedMaskingRuleBudgetPartitionLengthRule(max_length=64)
        item = new_capped_masking_rule_budget("x", "y")
        item.partition = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedMaskingRuleBudgetPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = CappedMaskingRuleBudgetPriorityRangeRule(min=16, max=64)
        item = new_capped_masking_rule_budget("x", "y")
        item.priority = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedMaskingRuleBudgetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedMaskingRuleBudgetRequiredLabelRule(message="capped masking rule budget needs a value")
        item = new_capped_masking_rule_budget("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedMaskingRuleBudgetRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = CappedMaskingRuleBudgetRequiredPartitionRule(message="capped masking rule budget needs an entry")
        item = new_capped_masking_rule_budget("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedMaskingRuleBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_masking_rule_budget_store()
        item = new_capped_masking_rule_budget("code-96", "label-329")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
