"""Tests of capped storage tier bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.rollup.capped_storage_tier_bundle import (
    CappedStorageTierBundleStatus,
    new_capped_storage_tier_bundle,
    new_memory_capped_storage_tier_bundle_store,
    to_capped_storage_tier_bundle_view,
    to_capped_storage_tier_bundle_views,
)


class CappedStorageTierBundleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_storage_tier_bundle("code-95", "title-804")
        self.assertEqual(item.status, CappedStorageTierBundleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_capped_storage_tier_bundle("code-95", "title-804")
        try:
            item.move_to(CappedStorageTierBundleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedStorageTierBundleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_storage_tier_bundle("code-95", "title-804")
        item.status = CappedStorageTierBundleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedStorageTierBundleStatus.PROPOSED)


class MemoryCappedStorageTierBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_storage_tier_bundle_store()
        item = new_capped_storage_tier_bundle("code-95", "title-804")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedStorageTierBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_storage_tier_bundle("code-95", "title-804")
        view = to_capped_storage_tier_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_storage_tier_bundle_views([item, item])), 2, "views")
