"""Tests of cursor mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.mapping.cursor_mapping import (
    CursorMappingStatus,
    default_cursor_mapping_engine,
    new_cursor_mapping,
    new_memory_cursor_mapping_store,
)


class CursorMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cursor_mapping("code-336", "name-84")
        self.assertEqual(item.status, CursorMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_cursor_mapping("code-336", "name-84")
        try:
            item.move_to(CursorMappingStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorMappingStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cursor_mapping("code-336", "name-84")
        item.status = CursorMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CursorMappingStatus.CREATED)


class MemoryCursorMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_mapping_store()
        item = new_cursor_mapping("code-336", "name-84")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_mapping_engine()
        item = new_cursor_mapping("code-336", "name-84")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
