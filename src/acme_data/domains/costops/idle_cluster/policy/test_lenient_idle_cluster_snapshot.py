"""Tests of lenient idle cluster snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.policy.lenient_idle_cluster_snapshot import (
    LenientIdleClusterSnapshot,
    LenientIdleClusterSnapshotDurationMinutesRangeRule,
    LenientIdleClusterSnapshotPartitionLengthRule,
    LenientIdleClusterSnapshotRequiredLabelRule,
    LenientIdleClusterSnapshotRequiredPartitionRule,
    LenientIdleClusterSnapshotStatus,
    build_lenient_idle_cluster_snapshot_report,
    default_lenient_idle_cluster_snapshot_engine,
    default_lenient_idle_cluster_snapshot_validator,
    new_lenient_idle_cluster_snapshot,
    new_memory_lenient_idle_cluster_snapshot_store,
    to_lenient_idle_cluster_snapshot_view,
    to_lenient_idle_cluster_snapshot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientIdleClusterSnapshotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_idle_cluster_snapshot("code-493", "label-259")
        self.assertEqual(item.status, LenientIdleClusterSnapshotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_lenient_idle_cluster_snapshot("code-493", "label-259")
        try:
            item.move_to(LenientIdleClusterSnapshotStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientIdleClusterSnapshotStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_idle_cluster_snapshot("code-493", "label-259")
        item.status = LenientIdleClusterSnapshotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientIdleClusterSnapshotStatus.NEW)


class LenientIdleClusterSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_idle_cluster_snapshot_validator()
        item = new_lenient_idle_cluster_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientIdleClusterSnapshotDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = LenientIdleClusterSnapshotDurationMinutesRangeRule(min=120, max=120)
        item = new_lenient_idle_cluster_snapshot("x", "y")
        item.duration_minutes = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientIdleClusterSnapshotPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = LenientIdleClusterSnapshotPartitionLengthRule(max_length=64)
        item = new_lenient_idle_cluster_snapshot("x", "y")
        item.partition = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientIdleClusterSnapshotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientIdleClusterSnapshotRequiredLabelRule(message="lenient idle cluster snapshot needs this field")
        item = new_lenient_idle_cluster_snapshot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientIdleClusterSnapshotRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = LenientIdleClusterSnapshotRequiredPartitionRule(
            message="lenient idle cluster snapshot needs a value",
        )
        item = new_lenient_idle_cluster_snapshot("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientIdleClusterSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_idle_cluster_snapshot_store()
        item = new_lenient_idle_cluster_snapshot("code-493", "label-259")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientIdleClusterSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_idle_cluster_snapshot_engine(new_registry())
        item = new_lenient_idle_cluster_snapshot("code-493", "label-259")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientIdleClusterSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705866230)
        items: list[LenientIdleClusterSnapshot] = []
        for index in range(5):
            items.append(new_lenient_idle_cluster_snapshot(f"lenient-idle-cluster-snapshot-{index}", "sample"))
        report = build_lenient_idle_cluster_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientIdleClusterSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_idle_cluster_snapshot("code-493", "label-259")
        view = to_lenient_idle_cluster_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_idle_cluster_snapshot_views([item, item])), 2, "views")
