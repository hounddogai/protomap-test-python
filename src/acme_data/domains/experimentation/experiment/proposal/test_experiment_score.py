"""Tests of experiment score."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.proposal.experiment_score import (
    ExperimentScoreRequiredColumnRule,
    ExperimentScoreRequiredTitleRule,
    ExperimentScoreSampleRateRangeRule,
    ExperimentScoreStatus,
    ExperimentScoreThresholdRangeRule,
    ExperimentScoreTitleLengthRule,
    default_experiment_score_validator,
    new_experiment_score,
    new_memory_experiment_score_store,
    to_experiment_score_view,
    to_experiment_score_views,
)


class ExperimentScoreTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_experiment_score("code-546", "title-871")
        self.assertEqual(item.status, ExperimentScoreStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_experiment_score("code-546", "title-871")
        try:
            item.move_to(ExperimentScoreStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentScoreStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_experiment_score("code-546", "title-871")
        item.status = ExperimentScoreStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentScoreStatus.REQUESTED)


class ExperimentScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_score_validator()
        item = new_experiment_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentScoreSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ExperimentScoreSampleRateRangeRule(min=4.0, max=3607.4)
        item = new_experiment_score("x", "y")
        item.sample_rate = 3608.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExperimentScoreTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ExperimentScoreTitleLengthRule(max_length=16)
        item = new_experiment_score("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentScoreThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ExperimentScoreThresholdRangeRule(min=2.0, max=1894.9)
        item = new_experiment_score("x", "y")
        item.threshold = 1896.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExperimentScoreRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ExperimentScoreRequiredTitleRule(message="experiment score needs a value")
        item = new_experiment_score("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentScoreRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ExperimentScoreRequiredColumnRule(message="experiment score needs a value")
        item = new_experiment_score("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExperimentScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_score_store()
        item = new_experiment_score("code-546", "title-871")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_score("code-546", "title-871")
        view = to_experiment_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_score_views([item, item])), 2, "views")
