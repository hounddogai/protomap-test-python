"""Tests of tiered parameter assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.exception.tiered_parameter_assignment import (
    TieredParameterAssignmentStatus,
    new_memory_tiered_parameter_assignment_store,
    new_tiered_parameter_assignment,
    to_tiered_parameter_assignment_view,
    to_tiered_parameter_assignment_views,
)


class TieredParameterAssignmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_parameter_assignment("code-3", "name-392")
        self.assertEqual(item.status, TieredParameterAssignmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_tiered_parameter_assignment("code-3", "name-392")
        try:
            item.move_to(TieredParameterAssignmentStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredParameterAssignmentStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_parameter_assignment("code-3", "name-392")
        item.status = TieredParameterAssignmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredParameterAssignmentStatus.PROPOSED)


class MemoryTieredParameterAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_parameter_assignment_store()
        item = new_tiered_parameter_assignment("code-3", "name-392")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredParameterAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_parameter_assignment("code-3", "name-392")
        view = to_tiered_parameter_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_parameter_assignment_views([item, item])), 2, "views")
