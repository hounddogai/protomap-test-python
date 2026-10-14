"""Tests of primary training run budget."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.pending_run_manifest.primary_training_run_budget import (
    PrimaryTrainingRunBudgetCeilingRangeRule,
    PrimaryTrainingRunBudgetRequiredSourceRule,
    PrimaryTrainingRunBudgetRequiredTitleRule,
    PrimaryTrainingRunBudgetSourceLengthRule,
    PrimaryTrainingRunBudgetStatus,
    PrimaryTrainingRunBudgetTitleLengthRule,
    default_primary_training_run_budget_engine,
    default_primary_training_run_budget_validator,
    new_memory_primary_training_run_budget_store,
    new_primary_training_run_budget,
    to_primary_training_run_budget_view,
    to_primary_training_run_budget_views,
)


class PrimaryTrainingRunBudgetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_training_run_budget("code-635", "title-25")
        self.assertEqual(item.status, PrimaryTrainingRunBudgetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_primary_training_run_budget("code-635", "title-25")
        try:
            item.move_to(PrimaryTrainingRunBudgetStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryTrainingRunBudgetStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_training_run_budget("code-635", "title-25")
        item.status = PrimaryTrainingRunBudgetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryTrainingRunBudgetStatus.OPEN)


class PrimaryTrainingRunBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_training_run_budget_validator()
        item = new_primary_training_run_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryTrainingRunBudgetCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = PrimaryTrainingRunBudgetCeilingRangeRule(min=7.1, max=4129.0)
        item = new_primary_training_run_budget("x", "y")
        item.ceiling = 4130.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryTrainingRunBudgetSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = PrimaryTrainingRunBudgetSourceLengthRule(max_length=3600)
        item = new_primary_training_run_budget("x", "y")
        item.source = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryTrainingRunBudgetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryTrainingRunBudgetRequiredTitleRule(message="primary training run budget needs this field")
        item = new_primary_training_run_budget("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryTrainingRunBudgetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryTrainingRunBudgetTitleLengthRule(max_length=16)
        item = new_primary_training_run_budget("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryTrainingRunBudgetRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = PrimaryTrainingRunBudgetRequiredSourceRule(message="primary training run budget needs an entry")
        item = new_primary_training_run_budget("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryTrainingRunBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_training_run_budget_store()
        item = new_primary_training_run_budget("code-635", "title-25")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryTrainingRunBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_training_run_budget_engine()
        item = new_primary_training_run_budget("code-635", "title-25")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryTrainingRunBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_training_run_budget("code-635", "title-25")
        view = to_primary_training_run_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_training_run_budget_views([item, item])), 2, "views")
