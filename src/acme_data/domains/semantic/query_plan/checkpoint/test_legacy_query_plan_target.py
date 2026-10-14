"""Tests of legacy query plan target."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.checkpoint.legacy_query_plan_target import (
    LegacyQueryPlanTargetStatus,
    new_legacy_query_plan_target,
    to_legacy_query_plan_target_view,
    to_legacy_query_plan_target_views,
)


class LegacyQueryPlanTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_query_plan_target("code-162", "name-252")
        self.assertEqual(item.status, LegacyQueryPlanTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_legacy_query_plan_target("code-162", "name-252")
        try:
            item.move_to(LegacyQueryPlanTargetStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyQueryPlanTargetStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_query_plan_target("code-162", "name-252")
        item.status = LegacyQueryPlanTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyQueryPlanTargetStatus.NEW)


class LegacyQueryPlanTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_query_plan_target("code-162", "name-252")
        view = to_legacy_query_plan_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_query_plan_target_views([item, item])), 2, "views")
