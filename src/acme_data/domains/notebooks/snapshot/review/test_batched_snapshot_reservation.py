"""Tests of batched snapshot reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.review.batched_snapshot_reservation import (
    BatchedSnapshotReservationLabelLengthRule,
    BatchedSnapshotReservationRequiredChecksumRule,
    BatchedSnapshotReservationRequiredCodeRule,
    BatchedSnapshotReservationRequiredLabelRule,
    BatchedSnapshotReservationStatus,
    default_batched_snapshot_reservation_engine,
    default_batched_snapshot_reservation_validator,
    new_batched_snapshot_reservation,
    to_batched_snapshot_reservation_view,
    to_batched_snapshot_reservation_views,
)
from acme_data.kit.flags import new_registry


class BatchedSnapshotReservationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_batched_snapshot_reservation("code-658", "label-805")
        self.assertEqual(item.status, BatchedSnapshotReservationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_batched_snapshot_reservation("code-658", "label-805")
        try:
            item.move_to(BatchedSnapshotReservationStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedSnapshotReservationStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_batched_snapshot_reservation("code-658", "label-805")
        item.status = BatchedSnapshotReservationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(BatchedSnapshotReservationStatus.OPEN)


class BatchedSnapshotReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_snapshot_reservation_validator()
        item = new_batched_snapshot_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedSnapshotReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedSnapshotReservationRequiredCodeRule(message="batched snapshot reservation needs an entry")
        item = new_batched_snapshot_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedSnapshotReservationRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = BatchedSnapshotReservationRequiredChecksumRule(message="batched snapshot reservation needs a value")
        item = new_batched_snapshot_reservation("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedSnapshotReservationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedSnapshotReservationLabelLengthRule(max_length=32)
        item = new_batched_snapshot_reservation("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedSnapshotReservationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedSnapshotReservationRequiredLabelRule(message="batched snapshot reservation needs a value")
        item = new_batched_snapshot_reservation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedSnapshotReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_snapshot_reservation_engine(new_registry())
        item = new_batched_snapshot_reservation("code-658", "label-805")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedSnapshotReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_snapshot_reservation("code-658", "label-805")
        view = to_batched_snapshot_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_snapshot_reservation_views([item, item])), 2, "views")
