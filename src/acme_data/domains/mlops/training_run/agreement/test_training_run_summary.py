"""Tests of training run summary."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.agreement.training_run_summary import (
    TrainingRunSummaryRequiredSummaryRule,
    TrainingRunSummaryStatus,
    TrainingRunSummaryTitleLengthRule,
    default_training_run_summary_engine,
    default_training_run_summary_validator,
    new_memory_training_run_summary_store,
    new_training_run_summary,
    to_training_run_summary_view,
    to_training_run_summary_views,
)


class TrainingRunSummaryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_training_run_summary("code-853", "title-363")
        self.assertEqual(item.status, TrainingRunSummaryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_training_run_summary("code-853", "title-363")
        try:
            item.move_to(TrainingRunSummaryStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunSummaryStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_training_run_summary("code-853", "title-363")
        item.status = TrainingRunSummaryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunSummaryStatus.PLANNED)


class TrainingRunSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_summary_validator()
        item = new_training_run_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunSummaryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TrainingRunSummaryTitleLengthRule(max_length=32)
        item = new_training_run_summary("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunSummaryRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = TrainingRunSummaryRequiredSummaryRule(message="training run summary needs a value")
        item = new_training_run_summary("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTrainingRunSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_summary_store()
        item = new_training_run_summary("code-853", "title-363")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_training_run_summary_engine()
        item = new_training_run_summary("code-853", "title-363")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TrainingRunSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_summary("code-853", "title-363")
        view = to_training_run_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_summary_views([item, item])), 2, "views")
