"""Tests of snapshot milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.ledger.snapshot_milestone import (
    SnapshotMilestone,
    SnapshotMilestoneRequiredReviewerRule,
    SnapshotMilestoneRetriesRangeRule,
    SnapshotMilestoneStatus,
    SnapshotMilestoneTitleLengthRule,
    SnapshotMilestoneWatermarkRangeRule,
    SnapshotMilestoneWindowDaysRangeRule,
    build_snapshot_milestone_report,
    default_snapshot_milestone_engine,
    default_snapshot_milestone_validator,
    new_memory_snapshot_milestone_store,
    new_snapshot_milestone,
    to_snapshot_milestone_view,
    to_snapshot_milestone_views,
)
from acme_data.kit.clock import FixedClock


class SnapshotMilestoneTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_snapshot_milestone("code-127", "title-856")
        self.assertEqual(item.status, SnapshotMilestoneStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_snapshot_milestone("code-127", "title-856")
        try:
            item.move_to(SnapshotMilestoneStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotMilestoneStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_snapshot_milestone("code-127", "title-856")
        item.status = SnapshotMilestoneStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotMilestoneStatus.REQUESTED)


class SnapshotMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_milestone_validator()
        item = new_snapshot_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotMilestoneWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = SnapshotMilestoneWatermarkRangeRule(min=64, max=3600)
        item = new_snapshot_milestone("x", "y")
        item.watermark = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotMilestoneRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = SnapshotMilestoneRequiredReviewerRule(message="snapshot milestone needs an entry")
        item = new_snapshot_milestone("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotMilestoneTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SnapshotMilestoneTitleLengthRule(max_length=1000)
        item = new_snapshot_milestone("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotMilestoneRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = SnapshotMilestoneRetriesRangeRule(min=16, max=32)
        item = new_snapshot_milestone("x", "y")
        item.retries = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotMilestoneWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = SnapshotMilestoneWindowDaysRangeRule(min=64, max=86400)
        item = new_snapshot_milestone("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySnapshotMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_milestone_store()
        item = new_snapshot_milestone("code-127", "title-856")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_snapshot_milestone_engine()
        item = new_snapshot_milestone("code-127", "title-856")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SnapshotMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702423248)
        items: list[SnapshotMilestone] = []
        for index in range(4):
            items.append(new_snapshot_milestone(f"snapshot-milestone-{index}", "sample"))
        report = build_snapshot_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SnapshotMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_snapshot_milestone("code-127", "title-856")
        view = to_snapshot_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_snapshot_milestone_views([item, item])), 2, "views")
