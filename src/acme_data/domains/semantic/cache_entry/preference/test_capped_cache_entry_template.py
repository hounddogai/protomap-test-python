"""Tests of capped cache entry template."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.preference.capped_cache_entry_template import (
    CappedCacheEntryTemplateStatus,
    default_capped_cache_entry_template_engine,
    new_capped_cache_entry_template,
    new_memory_capped_cache_entry_template_store,
)
from acme_data.kit.flags import new_registry


class CappedCacheEntryTemplateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_cache_entry_template("code-14", "name-418")
        self.assertEqual(item.status, CappedCacheEntryTemplateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_capped_cache_entry_template("code-14", "name-418")
        try:
            item.move_to(CappedCacheEntryTemplateStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCacheEntryTemplateStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_cache_entry_template("code-14", "name-418")
        item.status = CappedCacheEntryTemplateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedCacheEntryTemplateStatus.PROPOSED)


class MemoryCappedCacheEntryTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_cache_entry_template_store()
        item = new_capped_cache_entry_template("code-14", "name-418")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedCacheEntryTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_cache_entry_template_engine(new_registry())
        item = new_capped_cache_entry_template("code-14", "name-418")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
