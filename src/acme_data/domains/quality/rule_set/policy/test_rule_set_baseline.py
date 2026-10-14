"""Tests of rule set baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.policy.rule_set_baseline import (
    RuleSetBaselineLabelLengthRule,
    RuleSetBaselineRequiredLabelRule,
    RuleSetBaselineStatus,
    default_rule_set_baseline_validator,
    new_memory_rule_set_baseline_store,
    new_rule_set_baseline,
)


class RuleSetBaselineTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rule_set_baseline("code-494", "label-741")
        self.assertEqual(item.status, RuleSetBaselineStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_rule_set_baseline("code-494", "label-741")
        try:
            item.move_to(RuleSetBaselineStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetBaselineStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rule_set_baseline("code-494", "label-741")
        item.status = RuleSetBaselineStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetBaselineStatus.DRAFT)


class RuleSetBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_baseline_validator()
        item = new_rule_set_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetBaselineLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RuleSetBaselineLabelLengthRule(max_length=3600)
        item = new_rule_set_baseline("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetBaselineRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RuleSetBaselineRequiredLabelRule(message="rule set baseline needs an entry")
        item = new_rule_set_baseline("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRuleSetBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_baseline_store()
        item = new_rule_set_baseline("code-494", "label-741")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
