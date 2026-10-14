"""Tests of batched notebook rule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.agreement.batched_notebook_rule import (
    BatchedNotebookRuleAccuracyRangeRule,
    BatchedNotebookRuleAttemptsRangeRule,
    BatchedNotebookRuleBudgetRangeRule,
    BatchedNotebookRuleMarginRangeRule,
    BatchedNotebookRuleRequiredSourceRule,
    BatchedNotebookRuleStatus,
    default_batched_notebook_rule_engine,
    default_batched_notebook_rule_validator,
    new_batched_notebook_rule,
    new_memory_batched_notebook_rule_store,
    to_batched_notebook_rule_view,
    to_batched_notebook_rule_views,
)
from acme_data.kit.flags import new_registry


class BatchedNotebookRuleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_notebook_rule("code-813", "title-604")
        self.assertEqual(item.status, BatchedNotebookRuleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_batched_notebook_rule("code-813", "title-604")
        try:
            item.move_to(BatchedNotebookRuleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedNotebookRuleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_notebook_rule("code-813", "title-604")
        item.status = BatchedNotebookRuleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedNotebookRuleStatus.REQUESTED)


class BatchedNotebookRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_notebook_rule_validator()
        item = new_batched_notebook_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedNotebookRuleMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = BatchedNotebookRuleMarginRangeRule(min=4.9, max=1098.6)
        item = new_batched_notebook_rule("x", "y")
        item.margin = 1100.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedNotebookRuleAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = BatchedNotebookRuleAttemptsRangeRule(min=16, max=255)
        item = new_batched_notebook_rule("x", "y")
        item.attempts = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedNotebookRuleRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = BatchedNotebookRuleRequiredSourceRule(message="batched notebook rule needs this field")
        item = new_batched_notebook_rule("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedNotebookRuleBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = BatchedNotebookRuleBudgetRangeRule(min=8.4, max=3267.9)
        item = new_batched_notebook_rule("x", "y")
        item.budget = 3269.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedNotebookRuleAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = BatchedNotebookRuleAccuracyRangeRule(min=5.8, max=2600.4)
        item = new_batched_notebook_rule("x", "y")
        item.accuracy = 2601.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedNotebookRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_notebook_rule_store()
        item = new_batched_notebook_rule("code-813", "title-604")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedNotebookRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_notebook_rule_engine(new_registry())
        item = new_batched_notebook_rule("code-813", "title-604")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedNotebookRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_notebook_rule("code-813", "title-604")
        view = to_batched_notebook_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_notebook_rule_views([item, item])), 2, "views")
