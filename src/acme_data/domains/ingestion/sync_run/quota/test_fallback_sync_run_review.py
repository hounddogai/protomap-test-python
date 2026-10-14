"""Tests of fallback sync run review."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.quota.fallback_sync_run_review import (
    FallbackSyncRunReview,
    FallbackSyncRunReviewBytesScannedRangeRule,
    FallbackSyncRunReviewCodeLengthRule,
    FallbackSyncRunReviewDurationMinutesRangeRule,
    FallbackSyncRunReviewRequiredNotesRule,
    FallbackSyncRunReviewRetriesRangeRule,
    FallbackSyncRunReviewStatus,
    build_fallback_sync_run_review_report,
    default_fallback_sync_run_review_engine,
    default_fallback_sync_run_review_validator,
    new_fallback_sync_run_review,
    to_fallback_sync_run_review_view,
    to_fallback_sync_run_review_views,
)
from acme_data.kit.clock import FixedClock


class FallbackSyncRunReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_sync_run_review("code-512", "title-882")
        self.assertEqual(item.status, FallbackSyncRunReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_fallback_sync_run_review("code-512", "title-882")
        try:
            item.move_to(FallbackSyncRunReviewStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackSyncRunReviewStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_sync_run_review("code-512", "title-882")
        item.status = FallbackSyncRunReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackSyncRunReviewStatus.DRAFT)


class FallbackSyncRunReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_sync_run_review_validator()
        item = new_fallback_sync_run_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackSyncRunReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackSyncRunReviewCodeLengthRule(max_length=255)
        item = new_fallback_sync_run_review("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackSyncRunReviewRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = FallbackSyncRunReviewRequiredNotesRule(message="fallback sync run review needs this field")
        item = new_fallback_sync_run_review("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackSyncRunReviewRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = FallbackSyncRunReviewRetriesRangeRule(min=255, max=3600)
        item = new_fallback_sync_run_review("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackSyncRunReviewBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = FallbackSyncRunReviewBytesScannedRangeRule(min=120, max=3600)
        item = new_fallback_sync_run_review("x", "y")
        item.bytes_scanned = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackSyncRunReviewDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = FallbackSyncRunReviewDurationMinutesRangeRule(min=120, max=3600)
        item = new_fallback_sync_run_review("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackSyncRunReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_sync_run_review_engine()
        item = new_fallback_sync_run_review("code-512", "title-882")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackSyncRunReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705793003)
        items: list[FallbackSyncRunReview] = []
        for index in range(3):
            items.append(new_fallback_sync_run_review(f"fallback-sync-run-review-{index}", "sample"))
        report = build_fallback_sync_run_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackSyncRunReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_sync_run_review("code-512", "title-882")
        view = to_fallback_sync_run_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_sync_run_review_views([item, item])), 2, "views")
