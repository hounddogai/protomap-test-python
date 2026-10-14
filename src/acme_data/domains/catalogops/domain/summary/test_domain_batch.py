"""Tests of domain batch."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.summary.domain_batch import (
    DomainBatchStatus,
    new_domain_batch,
    new_memory_domain_batch_store,
)


class DomainBatchTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_domain_batch("code-524", "name-70")
        self.assertEqual(item.status, DomainBatchStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_domain_batch("code-524", "name-70")
        try:
            item.move_to(DomainBatchStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainBatchStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_domain_batch("code-524", "name-70")
        item.status = DomainBatchStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DomainBatchStatus.NEW)


class MemoryDomainBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_batch_store()
        item = new_domain_batch("code-524", "name-70")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
