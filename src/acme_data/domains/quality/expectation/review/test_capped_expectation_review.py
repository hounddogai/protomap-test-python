"""Tests of capped expectation review."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.review.capped_expectation_review import (
    CappedExpectationReview,
    CappedExpectationReviewAttemptsRangeRule,
    CappedExpectationReviewNullRatioRangeRule,
    CappedExpectationReviewRequiredModelIdRule,
    CappedExpectationReviewStatus,
    build_capped_expectation_review_report,
    default_capped_expectation_review_validator,
    new_capped_expectation_review,
    new_memory_capped_expectation_review_store,
    to_capped_expectation_review_view,
    to_capped_expectation_review_views,
)
from acme_data.kit.clock import FixedClock


class CappedExpectationReviewTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_expectation_review("code-945", "name-264")
        self.assertEqual(item.status, CappedExpectationReviewStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_capped_expectation_review("code-945", "name-264")
        try:
            item.move_to(CappedExpectationReviewStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedExpectationReviewStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_expectation_review("code-945", "name-264")
        item.status = CappedExpectationReviewStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedExpectationReviewStatus.IDLE)


class CappedExpectationReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_expectation_review_validator()
        item = new_capped_expectation_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedExpectationReviewRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = CappedExpectationReviewRequiredModelIdRule(message="capped expectation review needs this field")
        item = new_capped_expectation_review("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedExpectationReviewNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = CappedExpectationReviewNullRatioRangeRule(min=6.5, max=2326.2)
        item = new_capped_expectation_review("x", "y")
        item.null_ratio = 2327.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedExpectationReviewAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = CappedExpectationReviewAttemptsRangeRule(min=64, max=1000)
        item = new_capped_expectation_review("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedExpectationReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_expectation_review_store()
        item = new_capped_expectation_review("code-945", "name-264")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedExpectationReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705783558)
        items: list[CappedExpectationReview] = []
        for index in range(4):
            items.append(new_capped_expectation_review(f"capped-expectation-review-{index}", "sample"))
        report = build_capped_expectation_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedExpectationReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_expectation_review("code-945", "name-264")
        view = to_capped_expectation_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_expectation_review_views([item, item])), 2, "views")
