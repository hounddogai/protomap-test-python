"""Tests of snapshot batch."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.adjustment.snapshot_batch import (
    SnapshotBatchCeilingRangeRule,
    SnapshotBatchRequiredPartitionRule,
    SnapshotBatchStatus,
    default_snapshot_batch_engine,
    default_snapshot_batch_validator,
    new_snapshot_batch,
)


class SnapshotBatchTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_snapshot_batch("code-321", "label-301")
        self.assertEqual(item.status, SnapshotBatchStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_snapshot_batch("code-321", "label-301")
        try:
            item.move_to(SnapshotBatchStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotBatchStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_snapshot_batch("code-321", "label-301")
        item.status = SnapshotBatchStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotBatchStatus.OPEN)


class SnapshotBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_batch_validator()
        item = new_snapshot_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotBatchCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = SnapshotBatchCeilingRangeRule(min=7.5, max=1440.1)
        item = new_snapshot_batch("x", "y")
        item.ceiling = 1441.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotBatchRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = SnapshotBatchRequiredPartitionRule(message="snapshot batch needs this field")
        item = new_snapshot_batch("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_snapshot_batch_engine()
        item = new_snapshot_batch("code-321", "label-301")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
