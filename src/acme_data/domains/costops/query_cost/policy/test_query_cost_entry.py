"""Tests of query cost entry."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.policy.query_cost_entry import QueryCostEntryStatus, new_query_cost_entry


class QueryCostEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_query_cost_entry("code-770", "name-813")
        self.assertEqual(item.status, QueryCostEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_query_cost_entry("code-770", "name-813")
        try:
            item.move_to(QueryCostEntryStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostEntryStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_query_cost_entry("code-770", "name-813")
        item.status = QueryCostEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostEntryStatus.OPEN)
