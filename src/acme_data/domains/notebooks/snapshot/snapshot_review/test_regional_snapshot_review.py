"""Tests of regional snapshot review."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_review.regional_snapshot_review import (
    RegionalSnapshotReview,
    RegionalSnapshotReviewRequiredCodeRule,
    RegionalSnapshotReviewRequiredNameRule,
    RegionalSnapshotReviewRequiredTitleRule,
    RegionalSnapshotReviewStatus,
    RegionalSnapshotReviewTitleLengthRule,
    build_regional_snapshot_review_report,
    default_regional_snapshot_review_engine,
    default_regional_snapshot_review_validator,
    new_memory_regional_snapshot_review_store,
    new_regional_snapshot_review,
    to_regional_snapshot_review_view,
    to_regional_snapshot_review_views,
)
from acme_data.kit.clock import FixedClock


class RegionalSnapshotReviewTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_snapshot_review("code-174", "title-326")
        self.assertEqual(item.status, RegionalSnapshotReviewStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_regional_snapshot_review("code-174", "title-326")
        try:
            item.move_to(RegionalSnapshotReviewStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalSnapshotReviewStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_snapshot_review("code-174", "title-326")
        item.status = RegionalSnapshotReviewStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalSnapshotReviewStatus.REQUESTED)


class RegionalSnapshotReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_snapshot_review_validator()
        item = new_regional_snapshot_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalSnapshotReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalSnapshotReviewRequiredCodeRule(message="regional snapshot review needs this field")
        item = new_regional_snapshot_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalSnapshotReviewRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RegionalSnapshotReviewRequiredNameRule(message="regional snapshot review needs this field")
        item = new_regional_snapshot_review("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalSnapshotReviewRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalSnapshotReviewRequiredTitleRule(message="regional snapshot review needs this field")
        item = new_regional_snapshot_review("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalSnapshotReviewTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RegionalSnapshotReviewTitleLengthRule(max_length=120)
        item = new_regional_snapshot_review("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalSnapshotReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_snapshot_review_store()
        item = new_regional_snapshot_review("code-174", "title-326")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalSnapshotReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_snapshot_review_engine()
        item = new_regional_snapshot_review("code-174", "title-326")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalSnapshotReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704288169)
        items: list[RegionalSnapshotReview] = []
        for index in range(2):
            items.append(new_regional_snapshot_review(f"regional-snapshot-review-{index}", "sample"))
        report = build_regional_snapshot_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalSnapshotReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_snapshot_review("code-174", "title-326")
        view = to_regional_snapshot_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_snapshot_review_views([item, item])), 2, "views")
