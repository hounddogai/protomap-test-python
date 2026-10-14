"""Tests of rollback allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_draft.rollback_allocation import (
    RollbackAllocationStatus,
    new_rollback_allocation,
    to_rollback_allocation_view,
    to_rollback_allocation_views,
)


class RollbackAllocationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rollback_allocation("code-131", "title-437")
        self.assertEqual(item.status, RollbackAllocationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_rollback_allocation("code-131", "title-437")
        try:
            item.move_to(RollbackAllocationStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackAllocationStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rollback_allocation("code-131", "title-437")
        item.status = RollbackAllocationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollbackAllocationStatus.PROPOSED)


class RollbackAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_allocation("code-131", "title-437")
        view = to_rollback_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_allocation_views([item, item])), 2, "views")
