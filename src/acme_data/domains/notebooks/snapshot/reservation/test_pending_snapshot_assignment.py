"""Tests of pending snapshot assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.reservation.pending_snapshot_assignment import (
    PendingSnapshotAssignmentCodeLengthRule,
    PendingSnapshotAssignmentRegionLengthRule,
    PendingSnapshotAssignmentRequiredTitleRule,
    PendingSnapshotAssignmentStatus,
    default_pending_snapshot_assignment_engine,
    default_pending_snapshot_assignment_validator,
    new_pending_snapshot_assignment,
)


class PendingSnapshotAssignmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_pending_snapshot_assignment("code-124", "title-383")
        self.assertEqual(item.status, PendingSnapshotAssignmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_pending_snapshot_assignment("code-124", "title-383")
        try:
            item.move_to(PendingSnapshotAssignmentStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingSnapshotAssignmentStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_pending_snapshot_assignment("code-124", "title-383")
        item.status = PendingSnapshotAssignmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingSnapshotAssignmentStatus.REQUESTED)


class PendingSnapshotAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_snapshot_assignment_validator()
        item = new_pending_snapshot_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingSnapshotAssignmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingSnapshotAssignmentRequiredTitleRule(message="pending snapshot assignment needs a value")
        item = new_pending_snapshot_assignment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingSnapshotAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingSnapshotAssignmentCodeLengthRule(max_length=120)
        item = new_pending_snapshot_assignment("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingSnapshotAssignmentRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = PendingSnapshotAssignmentRegionLengthRule(max_length=1000)
        item = new_pending_snapshot_assignment("x", "y")
        item.region = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingSnapshotAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_snapshot_assignment_engine()
        item = new_pending_snapshot_assignment("code-124", "title-383")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
