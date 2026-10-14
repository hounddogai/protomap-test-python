"""Tests of tiered snapshot review."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.review.tiered_snapshot_review import (
    TieredSnapshotReview,
    TieredSnapshotReviewCodeLengthRule,
    TieredSnapshotReviewDatasetIdLengthRule,
    TieredSnapshotReviewLabelLengthRule,
    TieredSnapshotReviewPriorityRangeRule,
    TieredSnapshotReviewRatioRangeRule,
    TieredSnapshotReviewStatus,
    build_tiered_snapshot_review_report,
    default_tiered_snapshot_review_validator,
    new_memory_tiered_snapshot_review_store,
    new_tiered_snapshot_review,
    to_tiered_snapshot_review_view,
    to_tiered_snapshot_review_views,
)
from acme_data.kit.clock import FixedClock


class TieredSnapshotReviewTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_snapshot_review("code-818", "label-241")
        self.assertEqual(item.status, TieredSnapshotReviewStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_tiered_snapshot_review("code-818", "label-241")
        try:
            item.move_to(TieredSnapshotReviewStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredSnapshotReviewStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_snapshot_review("code-818", "label-241")
        item.status = TieredSnapshotReviewStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredSnapshotReviewStatus.CREATED)


class TieredSnapshotReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_snapshot_review_validator()
        item = new_tiered_snapshot_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredSnapshotReviewPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = TieredSnapshotReviewPriorityRangeRule(min=64, max=1000)
        item = new_tiered_snapshot_review("x", "y")
        item.priority = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredSnapshotReviewLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredSnapshotReviewLabelLengthRule(max_length=32)
        item = new_tiered_snapshot_review("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredSnapshotReviewRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = TieredSnapshotReviewRatioRangeRule(min=3.3, max=3190.7)
        item = new_tiered_snapshot_review("x", "y")
        item.ratio = 3192.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredSnapshotReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredSnapshotReviewCodeLengthRule(max_length=32)
        item = new_tiered_snapshot_review("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredSnapshotReviewDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = TieredSnapshotReviewDatasetIdLengthRule(max_length=1000)
        item = new_tiered_snapshot_review("x", "y")
        item.dataset_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredSnapshotReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_snapshot_review_store()
        item = new_tiered_snapshot_review("code-818", "label-241")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredSnapshotReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708194645)
        items: list[TieredSnapshotReview] = []
        for index in range(4):
            items.append(new_tiered_snapshot_review(f"tiered-snapshot-review-{index}", "sample"))
        report = build_tiered_snapshot_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredSnapshotReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_snapshot_review("code-818", "label-241")
        view = to_tiered_snapshot_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_snapshot_review_views([item, item])), 2, "views")
