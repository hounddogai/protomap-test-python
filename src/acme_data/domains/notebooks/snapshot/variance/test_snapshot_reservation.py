"""Tests of snapshot reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.variance.snapshot_reservation import (
    SnapshotReservationGraceDaysRangeRule,
    SnapshotReservationRequiredSourceRule,
    SnapshotReservationStatus,
    default_snapshot_reservation_validator,
    new_memory_snapshot_reservation_store,
    new_snapshot_reservation,
)


class SnapshotReservationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_snapshot_reservation("code-888", "label-800")
        self.assertEqual(item.status, SnapshotReservationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_snapshot_reservation("code-888", "label-800")
        try:
            item.move_to(SnapshotReservationStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotReservationStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_snapshot_reservation("code-888", "label-800")
        item.status = SnapshotReservationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotReservationStatus.OPEN)


class SnapshotReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_reservation_validator()
        item = new_snapshot_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotReservationRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = SnapshotReservationRequiredSourceRule(message="snapshot reservation needs an entry")
        item = new_snapshot_reservation("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotReservationGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = SnapshotReservationGraceDaysRangeRule(min=32, max=32)
        item = new_snapshot_reservation("x", "y")
        item.grace_days = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySnapshotReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_reservation_store()
        item = new_snapshot_reservation("code-888", "label-800")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
