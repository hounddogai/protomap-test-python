"""Tests of regional idle cluster variance."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.variance.regional_idle_cluster_variance import (
    RegionalIdleClusterVarianceStatus,
    new_memory_regional_idle_cluster_variance_store,
    new_regional_idle_cluster_variance,
    to_regional_idle_cluster_variance_view,
    to_regional_idle_cluster_variance_views,
)


class RegionalIdleClusterVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_idle_cluster_variance("code-642", "title-563")
        self.assertEqual(item.status, RegionalIdleClusterVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_regional_idle_cluster_variance("code-642", "title-563")
        try:
            item.move_to(RegionalIdleClusterVarianceStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalIdleClusterVarianceStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_idle_cluster_variance("code-642", "title-563")
        item.status = RegionalIdleClusterVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalIdleClusterVarianceStatus.PROPOSED)


class MemoryRegionalIdleClusterVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_idle_cluster_variance_store()
        item = new_regional_idle_cluster_variance("code-642", "title-563")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalIdleClusterVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_idle_cluster_variance("code-642", "title-563")
        view = to_regional_idle_cluster_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_idle_cluster_variance_views([item, item])), 2, "views")
