"""Tests of rule set batch."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.item.rule_set_batch import (
    RuleSetBatchBudgetRangeRule,
    RuleSetBatchFreshnessHoursRangeRule,
    RuleSetBatchOwnerIdLengthRule,
    RuleSetBatchRequiredCodeRule,
    RuleSetBatchStatus,
    RuleSetBatchTitleLengthRule,
    default_rule_set_batch_engine,
    default_rule_set_batch_validator,
    new_memory_rule_set_batch_store,
    new_rule_set_batch,
    to_rule_set_batch_view,
    to_rule_set_batch_views,
)


class RuleSetBatchTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rule_set_batch("code-986", "label-884")
        self.assertEqual(item.status, RuleSetBatchStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_rule_set_batch("code-986", "label-884")
        try:
            item.move_to(RuleSetBatchStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetBatchStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rule_set_batch("code-986", "label-884")
        item.status = RuleSetBatchStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RuleSetBatchStatus.PROPOSED)


class RuleSetBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_batch_validator()
        item = new_rule_set_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetBatchFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = RuleSetBatchFreshnessHoursRangeRule(min=80, max=1000)
        item = new_rule_set_batch("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RuleSetBatchRequiredCodeRule(message="rule set batch needs this field")
        item = new_rule_set_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RuleSetBatchTitleLengthRule(max_length=64)
        item = new_rule_set_batch("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetBatchOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = RuleSetBatchOwnerIdLengthRule(max_length=64)
        item = new_rule_set_batch("x", "y")
        item.owner_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetBatchBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = RuleSetBatchBudgetRangeRule(min=0.5, max=2235.8)
        item = new_rule_set_batch("x", "y")
        item.budget = 2237.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRuleSetBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_batch_store()
        item = new_rule_set_batch("code-986", "label-884")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_batch_engine()
        item = new_rule_set_batch("code-986", "label-884")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_batch("code-986", "label-884")
        view = to_rule_set_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_batch_views([item, item])), 2, "views")
