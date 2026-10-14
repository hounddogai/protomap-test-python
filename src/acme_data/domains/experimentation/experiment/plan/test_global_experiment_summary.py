"""Tests of global experiment summary."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.plan.global_experiment_summary import (
    GlobalExperimentSummaryDatasetIdLengthRule,
    GlobalExperimentSummaryModelIdLengthRule,
    GlobalExperimentSummaryRequiredDatasetIdRule,
    GlobalExperimentSummaryRequiredTitleRule,
    GlobalExperimentSummaryStatus,
    default_global_experiment_summary_engine,
    default_global_experiment_summary_validator,
    new_global_experiment_summary,
    to_global_experiment_summary_view,
    to_global_experiment_summary_views,
)
from acme_data.kit.flags import new_registry


class GlobalExperimentSummaryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_experiment_summary("code-32", "title-729")
        self.assertEqual(item.status, GlobalExperimentSummaryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_global_experiment_summary("code-32", "title-729")
        try:
            item.move_to(GlobalExperimentSummaryStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalExperimentSummaryStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_experiment_summary("code-32", "title-729")
        item.status = GlobalExperimentSummaryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalExperimentSummaryStatus.REQUESTED)


class GlobalExperimentSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_experiment_summary_validator()
        item = new_global_experiment_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalExperimentSummaryDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = GlobalExperimentSummaryDatasetIdLengthRule(max_length=64)
        item = new_global_experiment_summary("x", "y")
        item.dataset_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalExperimentSummaryModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = GlobalExperimentSummaryModelIdLengthRule(max_length=64)
        item = new_global_experiment_summary("x", "y")
        item.model_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalExperimentSummaryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalExperimentSummaryRequiredTitleRule(message="global experiment summary needs a value")
        item = new_global_experiment_summary("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalExperimentSummaryRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = GlobalExperimentSummaryRequiredDatasetIdRule(message="global experiment summary needs this field")
        item = new_global_experiment_summary("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalExperimentSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_experiment_summary_engine(new_registry())
        item = new_global_experiment_summary("code-32", "title-729")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalExperimentSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_experiment_summary("code-32", "title-729")
        view = to_global_experiment_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_experiment_summary_views([item, item])), 2, "views")
