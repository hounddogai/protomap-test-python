"""Tests of global domain checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_baseline.global_domain_checkpoint import (
    GlobalDomainCheckpointStatus,
    new_global_domain_checkpoint,
    new_memory_global_domain_checkpoint_store,
    to_global_domain_checkpoint_view,
    to_global_domain_checkpoint_views,
)


class GlobalDomainCheckpointTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_domain_checkpoint("code-244", "label-186")
        self.assertEqual(item.status, GlobalDomainCheckpointStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_global_domain_checkpoint("code-244", "label-186")
        try:
            item.move_to(GlobalDomainCheckpointStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalDomainCheckpointStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_domain_checkpoint("code-244", "label-186")
        item.status = GlobalDomainCheckpointStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalDomainCheckpointStatus.REQUESTED)


class MemoryGlobalDomainCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_domain_checkpoint_store()
        item = new_global_domain_checkpoint("code-244", "label-186")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalDomainCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_domain_checkpoint("code-244", "label-186")
        view = to_global_domain_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_domain_checkpoint_views([item, item])), 2, "views")
