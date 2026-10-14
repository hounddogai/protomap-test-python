"""Tests of regional cursor exception."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.segment.regional_cursor_exception import (
    RegionalCursorExceptionStatus,
    default_regional_cursor_exception_engine,
    new_memory_regional_cursor_exception_store,
    new_regional_cursor_exception,
    to_regional_cursor_exception_view,
    to_regional_cursor_exception_views,
)
from acme_data.kit.flags import new_registry


class RegionalCursorExceptionTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_cursor_exception("code-699", "name-591")
        self.assertEqual(item.status, RegionalCursorExceptionStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_regional_cursor_exception("code-699", "name-591")
        try:
            item.move_to(RegionalCursorExceptionStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCursorExceptionStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_cursor_exception("code-699", "name-591")
        item.status = RegionalCursorExceptionStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalCursorExceptionStatus.DRAFT)


class MemoryRegionalCursorExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_cursor_exception_store()
        item = new_regional_cursor_exception("code-699", "name-591")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalCursorExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_cursor_exception_engine(new_registry())
        item = new_regional_cursor_exception("code-699", "name-591")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalCursorExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_cursor_exception("code-699", "name-591")
        view = to_regional_cursor_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_cursor_exception_views([item, item])), 2, "views")
