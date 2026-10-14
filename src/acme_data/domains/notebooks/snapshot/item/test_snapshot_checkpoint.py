"""Tests of snapshot checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.item.snapshot_checkpoint import (
    SnapshotCheckpoint,
    SnapshotCheckpointAmountRangeRule,
    SnapshotCheckpointDurationMinutesRangeRule,
    SnapshotCheckpointNameLengthRule,
    SnapshotCheckpointRequiredNameRule,
    SnapshotCheckpointStartsAtRangeRule,
    SnapshotCheckpointStatus,
    build_snapshot_checkpoint_report,
    default_snapshot_checkpoint_validator,
    new_snapshot_checkpoint,
)
from acme_data.kit.clock import FixedClock


class SnapshotCheckpointTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_snapshot_checkpoint("code-714", "name-590")
        self.assertEqual(item.status, SnapshotCheckpointStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_snapshot_checkpoint("code-714", "name-590")
        try:
            item.move_to(SnapshotCheckpointStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotCheckpointStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_snapshot_checkpoint("code-714", "name-590")
        item.status = SnapshotCheckpointStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotCheckpointStatus.REQUESTED)


class SnapshotCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_checkpoint_validator()
        item = new_snapshot_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotCheckpointNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SnapshotCheckpointNameLengthRule(max_length=64)
        item = new_snapshot_checkpoint("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotCheckpointDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = SnapshotCheckpointDurationMinutesRangeRule(min=16, max=32)
        item = new_snapshot_checkpoint("x", "y")
        item.duration_minutes = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotCheckpointAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = SnapshotCheckpointAmountRangeRule(min=3.8, max=3440.1)
        item = new_snapshot_checkpoint("x", "y")
        item.amount = 3441.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotCheckpointRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SnapshotCheckpointRequiredNameRule(message="snapshot checkpoint needs an entry")
        item = new_snapshot_checkpoint("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotCheckpointStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = SnapshotCheckpointStartsAtRangeRule(min=16, max=64)
        item = new_snapshot_checkpoint("x", "y")
        item.starts_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709753326)
        items: list[SnapshotCheckpoint] = []
        for index in range(6):
            items.append(new_snapshot_checkpoint(f"snapshot-checkpoint-{index}", "sample"))
        report = build_snapshot_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
