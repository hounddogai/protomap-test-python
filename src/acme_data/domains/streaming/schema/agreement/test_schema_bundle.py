"""Tests of schema bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.agreement.schema_bundle import (
    SchemaBundleStatus,
    default_schema_bundle_engine,
    new_memory_schema_bundle_store,
    new_schema_bundle,
    to_schema_bundle_view,
    to_schema_bundle_views,
)


class SchemaBundleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_schema_bundle("code-153", "title-927")
        self.assertEqual(item.status, SchemaBundleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_schema_bundle("code-153", "title-927")
        try:
            item.move_to(SchemaBundleStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaBundleStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_schema_bundle("code-153", "title-927")
        item.status = SchemaBundleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SchemaBundleStatus.PLANNED)


class MemorySchemaBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_bundle_store()
        item = new_schema_bundle("code-153", "title-927")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_bundle_engine()
        item = new_schema_bundle("code-153", "title-927")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_bundle("code-153", "title-927")
        view = to_schema_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_bundle_views([item, item])), 2, "views")
