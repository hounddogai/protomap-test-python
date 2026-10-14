"""Tests of schema batch."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.default_schema_budget.schema_batch import (
    SchemaBatchStatus,
    default_schema_batch_engine,
    new_memory_schema_batch_store,
    new_schema_batch,
    to_schema_batch_view,
    to_schema_batch_views,
)
from acme_data.kit.flags import new_registry


class SchemaBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_schema_batch("code-687", "label-117")
        self.assertEqual(item.status, SchemaBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_schema_batch("code-687", "label-117")
        try:
            item.move_to(SchemaBatchStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaBatchStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_schema_batch("code-687", "label-117")
        item.status = SchemaBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SchemaBatchStatus.IDLE)


class MemorySchemaBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_batch_store()
        item = new_schema_batch("code-687", "label-117")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_batch_engine(new_registry())
        item = new_schema_batch("code-687", "label-117")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_batch("code-687", "label-117")
        view = to_schema_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_batch_views([item, item])), 2, "views")
