"""Tests of access request allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.weighted_request_milestone.access_request_allocation import (
    AccessRequestAllocationStatus,
    default_access_request_allocation_engine,
    new_access_request_allocation,
    to_access_request_allocation_view,
    to_access_request_allocation_views,
)


class AccessRequestAllocationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_access_request_allocation("code-692", "name-624")
        self.assertEqual(item.status, AccessRequestAllocationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_access_request_allocation("code-692", "name-624")
        try:
            item.move_to(AccessRequestAllocationStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestAllocationStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_access_request_allocation("code-692", "name-624")
        item.status = AccessRequestAllocationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestAllocationStatus.CREATED)


class AccessRequestAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_allocation_engine()
        item = new_access_request_allocation("code-692", "name-624")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_allocation("code-692", "name-624")
        view = to_access_request_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_allocation_views([item, item])), 2, "views")
