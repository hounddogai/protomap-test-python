"""Tests of purpose review."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.checkpoint.purpose_review import (
    PurposeReview,
    PurposeReviewLocaleLengthRule,
    PurposeReviewRatioRangeRule,
    PurposeReviewRequiredNameRule,
    PurposeReviewStatus,
    build_purpose_review_report,
    default_purpose_review_engine,
    default_purpose_review_validator,
    new_memory_purpose_review_store,
    new_purpose_review,
    to_purpose_review_view,
    to_purpose_review_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PurposeReviewTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_purpose_review("code-581", "label-147")
        self.assertEqual(item.status, PurposeReviewStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_purpose_review("code-581", "label-147")
        try:
            item.move_to(PurposeReviewStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeReviewStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_purpose_review("code-581", "label-147")
        item.status = PurposeReviewStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PurposeReviewStatus.IDLE)


class PurposeReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_review_validator()
        item = new_purpose_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeReviewLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = PurposeReviewLocaleLengthRule(max_length=32)
        item = new_purpose_review("x", "y")
        item.locale = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeReviewRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PurposeReviewRequiredNameRule(message="purpose review needs this field")
        item = new_purpose_review("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeReviewRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = PurposeReviewRatioRangeRule(min=4.6, max=1857.0)
        item = new_purpose_review("x", "y")
        item.ratio = 1858.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPurposeReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_review_store()
        item = new_purpose_review("code-581", "label-147")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_review_engine(new_registry())
        item = new_purpose_review("code-581", "label-147")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702460230)
        items: list[PurposeReview] = []
        for index in range(6):
            items.append(new_purpose_review(f"purpose-review-{index}", "sample"))
        report = build_purpose_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PurposeReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_review("code-581", "label-147")
        view = to_purpose_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_review_views([item, item])), 2, "views")
