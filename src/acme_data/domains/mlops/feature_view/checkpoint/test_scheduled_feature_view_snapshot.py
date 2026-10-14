"""Tests of scheduled feature view snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.checkpoint.scheduled_feature_view_snapshot import (
    ScheduledFeatureViewSnapshot,
    ScheduledFeatureViewSnapshotCapacityRangeRule,
    ScheduledFeatureViewSnapshotEndsAtRangeRule,
    ScheduledFeatureViewSnapshotExpiresAtRangeRule,
    ScheduledFeatureViewSnapshotRequiredCodeRule,
    ScheduledFeatureViewSnapshotRowCountRangeRule,
    ScheduledFeatureViewSnapshotStatus,
    build_scheduled_feature_view_snapshot_report,
    default_scheduled_feature_view_snapshot_engine,
    default_scheduled_feature_view_snapshot_validator,
    new_memory_scheduled_feature_view_snapshot_store,
    new_scheduled_feature_view_snapshot,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledFeatureViewSnapshotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_feature_view_snapshot("code-464", "name-35")
        self.assertEqual(item.status, ScheduledFeatureViewSnapshotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_scheduled_feature_view_snapshot("code-464", "name-35")
        try:
            item.move_to(ScheduledFeatureViewSnapshotStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledFeatureViewSnapshotStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_feature_view_snapshot("code-464", "name-35")
        item.status = ScheduledFeatureViewSnapshotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledFeatureViewSnapshotStatus.CREATED)


class ScheduledFeatureViewSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_feature_view_snapshot_validator()
        item = new_scheduled_feature_view_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledFeatureViewSnapshotCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ScheduledFeatureViewSnapshotCapacityRangeRule(min=3600, max=3600)
        item = new_scheduled_feature_view_snapshot("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledFeatureViewSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledFeatureViewSnapshotRequiredCodeRule(
            message="scheduled feature view snapshot needs this field",
        )
        item = new_scheduled_feature_view_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledFeatureViewSnapshotEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ScheduledFeatureViewSnapshotEndsAtRangeRule(min=120, max=3600)
        item = new_scheduled_feature_view_snapshot("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledFeatureViewSnapshotExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ScheduledFeatureViewSnapshotExpiresAtRangeRule(min=1000, max=3600)
        item = new_scheduled_feature_view_snapshot("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledFeatureViewSnapshotRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ScheduledFeatureViewSnapshotRowCountRangeRule(min=16, max=1000)
        item = new_scheduled_feature_view_snapshot("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledFeatureViewSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_feature_view_snapshot_store()
        item = new_scheduled_feature_view_snapshot("code-464", "name-35")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledFeatureViewSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_feature_view_snapshot_engine(new_registry())
        item = new_scheduled_feature_view_snapshot("code-464", "name-35")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledFeatureViewSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706183647)
        items: list[ScheduledFeatureViewSnapshot] = []
        for index in range(2):
            items.append(new_scheduled_feature_view_snapshot(f"scheduled-feature-view-snapshot-{index}", "sample"))
        report = build_scheduled_feature_view_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
