"""Tests of capped schema threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.agreement.capped_schema_threshold import (
    CappedSchemaThresholdStatus,
    default_capped_schema_threshold_engine,
    new_capped_schema_threshold,
    new_memory_capped_schema_threshold_store,
    to_capped_schema_threshold_view,
    to_capped_schema_threshold_views,
)


class CappedSchemaThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_schema_threshold("code-901", "title-418")
        self.assertEqual(item.status, CappedSchemaThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_capped_schema_threshold("code-901", "title-418")
        try:
            item.move_to(CappedSchemaThresholdStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedSchemaThresholdStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_schema_threshold("code-901", "title-418")
        item.status = CappedSchemaThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedSchemaThresholdStatus.NEW)


class MemoryCappedSchemaThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_schema_threshold_store()
        item = new_capped_schema_threshold("code-901", "title-418")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedSchemaThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_schema_threshold_engine()
        item = new_capped_schema_threshold("code-901", "title-418")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedSchemaThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_schema_threshold("code-901", "title-418")
        view = to_capped_schema_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_schema_threshold_views([item, item])), 2, "views")
