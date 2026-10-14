"""Tests of dead letter mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_schedule.dead_letter_mapping import (
    DeadLetterMappingStatus,
    new_dead_letter_mapping,
    new_memory_dead_letter_mapping_store,
)


class DeadLetterMappingTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_dead_letter_mapping("code-997", "name-865")
        self.assertEqual(item.status, DeadLetterMappingStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_dead_letter_mapping("code-997", "name-865")
        try:
            item.move_to(DeadLetterMappingStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterMappingStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_dead_letter_mapping("code-997", "name-865")
        item.status = DeadLetterMappingStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterMappingStatus.PROPOSED)


class MemoryDeadLetterMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_mapping_store()
        item = new_dead_letter_mapping("code-997", "name-865")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
