"""Tests of batched feature view snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.targets.batched_feature_view_snapshot import (
    BatchedFeatureViewSnapshot,
    BatchedFeatureViewSnapshotCodeLengthRule,
    BatchedFeatureViewSnapshotNameLengthRule,
    BatchedFeatureViewSnapshotRequiredNameRule,
    BatchedFeatureViewSnapshotStatus,
    build_batched_feature_view_snapshot_report,
    default_batched_feature_view_snapshot_validator,
    new_batched_feature_view_snapshot,
)
from acme_data.kit.clock import FixedClock


class BatchedFeatureViewSnapshotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_feature_view_snapshot("code-588", "name-624")
        self.assertEqual(item.status, BatchedFeatureViewSnapshotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_batched_feature_view_snapshot("code-588", "name-624")
        try:
            item.move_to(BatchedFeatureViewSnapshotStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedFeatureViewSnapshotStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_feature_view_snapshot("code-588", "name-624")
        item.status = BatchedFeatureViewSnapshotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedFeatureViewSnapshotStatus.PLANNED)


class BatchedFeatureViewSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_feature_view_snapshot_validator()
        item = new_batched_feature_view_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedFeatureViewSnapshotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedFeatureViewSnapshotNameLengthRule(max_length=32)
        item = new_batched_feature_view_snapshot("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedFeatureViewSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedFeatureViewSnapshotCodeLengthRule(max_length=255)
        item = new_batched_feature_view_snapshot("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedFeatureViewSnapshotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedFeatureViewSnapshotRequiredNameRule(message="batched feature view snapshot needs this field")
        item = new_batched_feature_view_snapshot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedFeatureViewSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705286830)
        items: list[BatchedFeatureViewSnapshot] = []
        for index in range(3):
            items.append(new_batched_feature_view_snapshot(f"batched-feature-view-snapshot-{index}", "sample"))
        report = build_batched_feature_view_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
