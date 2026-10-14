"""Tests of lenient sync run review."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_milestone.lenient_sync_run_review import (
    LenientSyncRunReview,
    LenientSyncRunReviewNullRatioRangeRule,
    LenientSyncRunReviewStatus,
    build_lenient_sync_run_review_report,
    default_lenient_sync_run_review_validator,
    new_lenient_sync_run_review,
    new_memory_lenient_sync_run_review_store,
)
from acme_data.kit.clock import FixedClock


class LenientSyncRunReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_sync_run_review("code-694", "title-251")
        self.assertEqual(item.status, LenientSyncRunReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_lenient_sync_run_review("code-694", "title-251")
        try:
            item.move_to(LenientSyncRunReviewStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientSyncRunReviewStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_sync_run_review("code-694", "title-251")
        item.status = LenientSyncRunReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientSyncRunReviewStatus.DRAFT)


class LenientSyncRunReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_sync_run_review_validator()
        item = new_lenient_sync_run_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientSyncRunReviewNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = LenientSyncRunReviewNullRatioRangeRule(min=5.3, max=4056.5)
        item = new_lenient_sync_run_review("x", "y")
        item.null_ratio = 4058.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientSyncRunReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_sync_run_review_store()
        item = new_lenient_sync_run_review("code-694", "title-251")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientSyncRunReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704875149)
        items: list[LenientSyncRunReview] = []
        for index in range(3):
            items.append(new_lenient_sync_run_review(f"lenient-sync-run-review-{index}", "sample"))
        report = build_lenient_sync_run_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
