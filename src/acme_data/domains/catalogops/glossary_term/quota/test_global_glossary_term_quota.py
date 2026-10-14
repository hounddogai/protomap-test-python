"""Tests of global glossary term quota."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.quota.global_glossary_term_quota import (
    GlobalGlossaryTermQuotaStatus,
    new_global_glossary_term_quota,
    new_memory_global_glossary_term_quota_store,
)


class GlobalGlossaryTermQuotaTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_glossary_term_quota("code-955", "name-133")
        self.assertEqual(item.status, GlobalGlossaryTermQuotaStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_global_glossary_term_quota("code-955", "name-133")
        try:
            item.move_to(GlobalGlossaryTermQuotaStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalGlossaryTermQuotaStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_glossary_term_quota("code-955", "name-133")
        item.status = GlobalGlossaryTermQuotaStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalGlossaryTermQuotaStatus.REQUESTED)


class MemoryGlobalGlossaryTermQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_glossary_term_quota_store()
        item = new_global_glossary_term_quota("code-955", "name-133")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
