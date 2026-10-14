"""Tests of throttle assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.assignment.throttle_assignment import (
    ThrottleAssignmentStatus,
    new_memory_throttle_assignment_store,
    new_throttle_assignment,
)


class ThrottleAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_throttle_assignment("code-797", "name-133")
        self.assertEqual(item.status, ThrottleAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_throttle_assignment("code-797", "name-133")
        try:
            item.move_to(ThrottleAssignmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleAssignmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_throttle_assignment("code-797", "name-133")
        item.status = ThrottleAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleAssignmentStatus.NEW)


class MemoryThrottleAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_assignment_store()
        item = new_throttle_assignment("code-797", "name-133")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
