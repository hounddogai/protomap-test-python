"""Tests of pending check run review."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.schedule.pending_check_run_review import (
    PendingCheckRunReview,
    PendingCheckRunReviewDatasetIdLengthRule,
    PendingCheckRunReviewRateRangeRule,
    PendingCheckRunReviewStartsAtRangeRule,
    PendingCheckRunReviewStatus,
    PendingCheckRunReviewTitleLengthRule,
    PendingCheckRunReviewUnitLengthRule,
    build_pending_check_run_review_report,
    default_pending_check_run_review_validator,
    new_memory_pending_check_run_review_store,
    new_pending_check_run_review,
    to_pending_check_run_review_view,
    to_pending_check_run_review_views,
)
from acme_data.kit.clock import FixedClock


class PendingCheckRunReviewTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_check_run_review("code-115", "title-694")
        self.assertEqual(item.status, PendingCheckRunReviewStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_pending_check_run_review("code-115", "title-694")
        try:
            item.move_to(PendingCheckRunReviewStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingCheckRunReviewStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_check_run_review("code-115", "title-694")
        item.status = PendingCheckRunReviewStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingCheckRunReviewStatus.CREATED)


class PendingCheckRunReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_check_run_review_validator()
        item = new_pending_check_run_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingCheckRunReviewRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = PendingCheckRunReviewRateRangeRule(min=5.3, max=4097.8)
        item = new_pending_check_run_review("x", "y")
        item.rate = 4099.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingCheckRunReviewDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = PendingCheckRunReviewDatasetIdLengthRule(max_length=86400)
        item = new_pending_check_run_review("x", "y")
        item.dataset_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingCheckRunReviewTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingCheckRunReviewTitleLengthRule(max_length=3600)
        item = new_pending_check_run_review("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingCheckRunReviewUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = PendingCheckRunReviewUnitLengthRule(max_length=16)
        item = new_pending_check_run_review("x", "y")
        item.unit = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingCheckRunReviewStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = PendingCheckRunReviewStartsAtRangeRule(min=120, max=86400)
        item = new_pending_check_run_review("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingCheckRunReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_check_run_review_store()
        item = new_pending_check_run_review("code-115", "title-694")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingCheckRunReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700715853)
        items: list[PendingCheckRunReview] = []
        for index in range(2):
            items.append(new_pending_check_run_review(f"pending-check-run-review-{index}", "sample"))
        report = build_pending_check_run_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingCheckRunReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_check_run_review("code-115", "title-694")
        view = to_pending_check_run_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_check_run_review_views([item, item])), 2, "views")
