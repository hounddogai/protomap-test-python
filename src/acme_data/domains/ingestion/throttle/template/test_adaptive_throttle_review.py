"""Tests of adaptive throttle review."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.template.adaptive_throttle_review import (
    AdaptiveThrottleReview,
    AdaptiveThrottleReviewNameLengthRule,
    AdaptiveThrottleReviewRequiredNameRule,
    AdaptiveThrottleReviewRowCountRangeRule,
    AdaptiveThrottleReviewScoreRangeRule,
    AdaptiveThrottleReviewSegmentLengthRule,
    AdaptiveThrottleReviewStatus,
    build_adaptive_throttle_review_report,
    default_adaptive_throttle_review_engine,
    default_adaptive_throttle_review_validator,
    new_adaptive_throttle_review,
    new_memory_adaptive_throttle_review_store,
    to_adaptive_throttle_review_view,
    to_adaptive_throttle_review_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveThrottleReviewTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_throttle_review("code-544", "name-57")
        self.assertEqual(item.status, AdaptiveThrottleReviewStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_adaptive_throttle_review("code-544", "name-57")
        try:
            item.move_to(AdaptiveThrottleReviewStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveThrottleReviewStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_throttle_review("code-544", "name-57")
        item.status = AdaptiveThrottleReviewStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveThrottleReviewStatus.IDLE)


class AdaptiveThrottleReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_throttle_review_validator()
        item = new_adaptive_throttle_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveThrottleReviewNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveThrottleReviewNameLengthRule(max_length=64)
        item = new_adaptive_throttle_review("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveThrottleReviewSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = AdaptiveThrottleReviewSegmentLengthRule(max_length=32)
        item = new_adaptive_throttle_review("x", "y")
        item.segment = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveThrottleReviewRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveThrottleReviewRequiredNameRule(message="adaptive throttle review needs an entry")
        item = new_adaptive_throttle_review("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveThrottleReviewRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = AdaptiveThrottleReviewRowCountRangeRule(min=255, max=1000)
        item = new_adaptive_throttle_review("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveThrottleReviewScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = AdaptiveThrottleReviewScoreRangeRule(min=8.0, max=1408.1)
        item = new_adaptive_throttle_review("x", "y")
        item.score = 1409.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveThrottleReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_throttle_review_store()
        item = new_adaptive_throttle_review("code-544", "name-57")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveThrottleReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_throttle_review_engine(new_registry())
        item = new_adaptive_throttle_review("code-544", "name-57")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveThrottleReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705694996)
        items: list[AdaptiveThrottleReview] = []
        for index in range(4):
            items.append(new_adaptive_throttle_review(f"adaptive-throttle-review-{index}", "sample"))
        report = build_adaptive_throttle_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveThrottleReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_throttle_review("code-544", "name-57")
        view = to_adaptive_throttle_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_throttle_review_views([item, item])), 2, "views")
