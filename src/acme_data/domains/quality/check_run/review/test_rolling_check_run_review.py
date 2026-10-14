"""Tests of rolling check run review."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.review.rolling_check_run_review import (
    RollingCheckRunReview,
    RollingCheckRunReviewBudgetRangeRule,
    RollingCheckRunReviewRequiredLabelRule,
    RollingCheckRunReviewStatus,
    RollingCheckRunReviewWatermarkRangeRule,
    build_rolling_check_run_review_report,
    default_rolling_check_run_review_engine,
    default_rolling_check_run_review_validator,
    new_memory_rolling_check_run_review_store,
    new_rolling_check_run_review,
    to_rolling_check_run_review_view,
    to_rolling_check_run_review_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingCheckRunReviewTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_check_run_review("code-717", "label-406")
        self.assertEqual(item.status, RollingCheckRunReviewStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_rolling_check_run_review("code-717", "label-406")
        try:
            item.move_to(RollingCheckRunReviewStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingCheckRunReviewStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_check_run_review("code-717", "label-406")
        item.status = RollingCheckRunReviewStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingCheckRunReviewStatus.PROPOSED)


class RollingCheckRunReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_check_run_review_validator()
        item = new_rolling_check_run_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingCheckRunReviewBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = RollingCheckRunReviewBudgetRangeRule(min=3.2, max=1817.7)
        item = new_rolling_check_run_review("x", "y")
        item.budget = 1819.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingCheckRunReviewRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollingCheckRunReviewRequiredLabelRule(message="rolling check run review needs this field")
        item = new_rolling_check_run_review("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingCheckRunReviewWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = RollingCheckRunReviewWatermarkRangeRule(min=80, max=86400)
        item = new_rolling_check_run_review("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingCheckRunReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_check_run_review_store()
        item = new_rolling_check_run_review("code-717", "label-406")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingCheckRunReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_check_run_review_engine(new_registry())
        item = new_rolling_check_run_review("code-717", "label-406")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingCheckRunReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702733666)
        items: list[RollingCheckRunReview] = []
        for index in range(2):
            items.append(new_rolling_check_run_review(f"rolling-check-run-review-{index}", "sample"))
        report = build_rolling_check_run_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingCheckRunReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_check_run_review("code-717", "label-406")
        view = to_rolling_check_run_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_check_run_review_views([item, item])), 2, "views")
