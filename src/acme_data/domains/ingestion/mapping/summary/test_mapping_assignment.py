"""Tests of mapping assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.summary.mapping_assignment import (
    MappingAssignmentStatus,
    new_mapping_assignment,
    new_memory_mapping_assignment_store,
)


class MappingAssignmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_mapping_assignment("code-907", "title-345")
        self.assertEqual(item.status, MappingAssignmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_mapping_assignment("code-907", "title-345")
        try:
            item.move_to(MappingAssignmentStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingAssignmentStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_mapping_assignment("code-907", "title-345")
        item.status = MappingAssignmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MappingAssignmentStatus.PROPOSED)


class MemoryMappingAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_assignment_store()
        item = new_mapping_assignment("code-907", "title-345")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
