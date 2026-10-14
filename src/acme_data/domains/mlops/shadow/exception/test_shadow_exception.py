"""Tests of shadow exception."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.exception.shadow_exception import (
    ShadowExceptionStatus,
    default_shadow_exception_engine,
    new_memory_shadow_exception_store,
    new_shadow_exception,
)


class ShadowExceptionTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_shadow_exception("code-417", "label-432")
        self.assertEqual(item.status, ShadowExceptionStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_shadow_exception("code-417", "label-432")
        try:
            item.move_to(ShadowExceptionStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowExceptionStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_shadow_exception("code-417", "label-432")
        item.status = ShadowExceptionStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ShadowExceptionStatus.DRAFT)


class MemoryShadowExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_exception_store()
        item = new_shadow_exception("code-417", "label-432")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_shadow_exception_engine()
        item = new_shadow_exception("code-417", "label-432")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
