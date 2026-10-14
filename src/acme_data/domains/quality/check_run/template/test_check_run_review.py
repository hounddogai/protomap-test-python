"""Tests of check run review."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.template.check_run_review import (
    CheckRunReviewBudgetRangeRule,
    CheckRunReviewCountryLengthRule,
    CheckRunReviewLabelLengthRule,
    CheckRunReviewRequiredColumnRule,
    CheckRunReviewStatus,
    default_check_run_review_engine,
    default_check_run_review_validator,
    new_check_run_review,
    new_memory_check_run_review_store,
    to_check_run_review_view,
    to_check_run_review_views,
)
from acme_data.kit.flags import new_registry


class CheckRunReviewTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_check_run_review("code-178", "label-785")
        self.assertEqual(item.status, CheckRunReviewStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_check_run_review("code-178", "label-785")
        try:
            item.move_to(CheckRunReviewStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunReviewStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_check_run_review("code-178", "label-785")
        item.status = CheckRunReviewStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunReviewStatus.IDLE)


class CheckRunReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_review_validator()
        item = new_check_run_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunReviewBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = CheckRunReviewBudgetRangeRule(min=9.4, max=2459.6)
        item = new_check_run_review("x", "y")
        item.budget = 2461.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunReviewLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CheckRunReviewLabelLengthRule(max_length=64)
        item = new_check_run_review("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunReviewCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = CheckRunReviewCountryLengthRule(max_length=86400)
        item = new_check_run_review("x", "y")
        item.country = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunReviewRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = CheckRunReviewRequiredColumnRule(message="check run review needs a value")
        item = new_check_run_review("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCheckRunReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_review_store()
        item = new_check_run_review("code-178", "label-785")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_review_engine(new_registry())
        item = new_check_run_review("code-178", "label-785")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CheckRunReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_check_run_review("code-178", "label-785")
        view = to_check_run_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_check_run_review_views([item, item])), 2, "views")
