"""Tests of legacy idle cluster summary."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.targets.legacy_idle_cluster_summary import (
    LegacyIdleClusterSummaryStatus,
    new_legacy_idle_cluster_summary,
)


class LegacyIdleClusterSummaryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_idle_cluster_summary("code-341", "name-897")
        self.assertEqual(item.status, LegacyIdleClusterSummaryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_legacy_idle_cluster_summary("code-341", "name-897")
        try:
            item.move_to(LegacyIdleClusterSummaryStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyIdleClusterSummaryStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_idle_cluster_summary("code-341", "name-897")
        item.status = LegacyIdleClusterSummaryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyIdleClusterSummaryStatus.OPEN)
