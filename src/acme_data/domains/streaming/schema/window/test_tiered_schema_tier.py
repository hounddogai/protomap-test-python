"""Tests of tiered schema tier."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.window.tiered_schema_tier import (
    TieredSchemaTierStatus,
    new_memory_tiered_schema_tier_store,
    new_tiered_schema_tier,
    to_tiered_schema_tier_view,
    to_tiered_schema_tier_views,
)


class TieredSchemaTierTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_schema_tier("code-608", "name-78")
        self.assertEqual(item.status, TieredSchemaTierStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_tiered_schema_tier("code-608", "name-78")
        try:
            item.move_to(TieredSchemaTierStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredSchemaTierStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_schema_tier("code-608", "name-78")
        item.status = TieredSchemaTierStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredSchemaTierStatus.NEW)


class MemoryTieredSchemaTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_schema_tier_store()
        item = new_tiered_schema_tier("code-608", "name-78")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredSchemaTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_schema_tier("code-608", "name-78")
        view = to_tiered_schema_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_schema_tier_views([item, item])), 2, "views")
