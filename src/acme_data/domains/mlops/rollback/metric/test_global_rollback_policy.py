"""Tests of global rollback policy."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.metric.global_rollback_policy import (
    GlobalRollbackPolicyStatus,
    new_global_rollback_policy,
    to_global_rollback_policy_view,
    to_global_rollback_policy_views,
)


class GlobalRollbackPolicyTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_global_rollback_policy("code-407", "label-384")
        self.assertEqual(item.status, GlobalRollbackPolicyStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_global_rollback_policy("code-407", "label-384")
        try:
            item.move_to(GlobalRollbackPolicyStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalRollbackPolicyStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_global_rollback_policy("code-407", "label-384")
        item.status = GlobalRollbackPolicyStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlobalRollbackPolicyStatus.OPEN)


class GlobalRollbackPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_rollback_policy("code-407", "label-384")
        view = to_global_rollback_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_rollback_policy_views([item, item])), 2, "views")
