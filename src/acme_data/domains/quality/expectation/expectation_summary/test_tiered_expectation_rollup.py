"""Tests of tiered expectation rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_summary.tiered_expectation_rollup import (
    TieredExpectationRollupStatus,
    new_tiered_expectation_rollup,
    to_tiered_expectation_rollup_view,
    to_tiered_expectation_rollup_views,
)


class TieredExpectationRollupTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_expectation_rollup("code-233", "label-245")
        self.assertEqual(item.status, TieredExpectationRollupStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_tiered_expectation_rollup("code-233", "label-245")
        try:
            item.move_to(TieredExpectationRollupStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredExpectationRollupStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_expectation_rollup("code-233", "label-245")
        item.status = TieredExpectationRollupStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredExpectationRollupStatus.PROPOSED)


class TieredExpectationRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_expectation_rollup("code-233", "label-245")
        view = to_tiered_expectation_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_expectation_rollup_views([item, item])), 2, "views")
