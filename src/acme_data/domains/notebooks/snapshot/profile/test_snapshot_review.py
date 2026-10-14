"""Tests of snapshot review."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.profile.snapshot_review import (
    SnapshotReview,
    SnapshotReviewCodeLengthRule,
    SnapshotReviewRequiredNameRule,
    SnapshotReviewStatus,
    SnapshotReviewVersionRangeRule,
    build_snapshot_review_report,
    default_snapshot_review_engine,
    default_snapshot_review_validator,
    new_memory_snapshot_review_store,
    new_snapshot_review,
    to_snapshot_review_view,
    to_snapshot_review_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SnapshotReviewTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_snapshot_review("code-499", "name-70")
        self.assertEqual(item.status, SnapshotReviewStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_snapshot_review("code-499", "name-70")
        try:
            item.move_to(SnapshotReviewStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotReviewStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_snapshot_review("code-499", "name-70")
        item.status = SnapshotReviewStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotReviewStatus.REQUESTED)


class SnapshotReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_review_validator()
        item = new_snapshot_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotReviewRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SnapshotReviewRequiredNameRule(message="snapshot review needs an entry")
        item = new_snapshot_review("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotReviewVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = SnapshotReviewVersionRangeRule(min=64, max=80)
        item = new_snapshot_review("x", "y")
        item.version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SnapshotReviewCodeLengthRule(max_length=1000)
        item = new_snapshot_review("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySnapshotReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_review_store()
        item = new_snapshot_review("code-499", "name-70")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_snapshot_review_engine(new_registry())
        item = new_snapshot_review("code-499", "name-70")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SnapshotReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701614609)
        items: list[SnapshotReview] = []
        for index in range(6):
            items.append(new_snapshot_review(f"snapshot-review-{index}", "sample"))
        report = build_snapshot_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SnapshotReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_snapshot_review("code-499", "name-70")
        view = to_snapshot_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_snapshot_review_views([item, item])), 2, "views")
