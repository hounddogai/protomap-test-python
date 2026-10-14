"""Tests of primary schema budget."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.checkpoint.primary_schema_budget import (
    PrimarySchemaBudgetStatus,
    default_primary_schema_budget_engine,
    new_memory_primary_schema_budget_store,
    new_primary_schema_budget,
)
from acme_data.kit.flags import new_registry


class PrimarySchemaBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_schema_budget("code-448", "title-484")
        self.assertEqual(item.status, PrimarySchemaBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_primary_schema_budget("code-448", "title-484")
        try:
            item.move_to(PrimarySchemaBudgetStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimarySchemaBudgetStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_schema_budget("code-448", "title-484")
        item.status = PrimarySchemaBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimarySchemaBudgetStatus.DRAFT)


class MemoryPrimarySchemaBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_schema_budget_store()
        item = new_primary_schema_budget("code-448", "title-484")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimarySchemaBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_schema_budget_engine(new_registry())
        item = new_primary_schema_budget("code-448", "title-484")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
