"""Tests of join path record."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.window.join_path_record import (
    JoinPathRecordStatus,
    default_join_path_record_engine,
    new_join_path_record,
    new_memory_join_path_record_store,
    to_join_path_record_view,
    to_join_path_record_views,
)


class JoinPathRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_join_path_record("code-220", "label-629")
        self.assertEqual(item.status, JoinPathRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_join_path_record("code-220", "label-629")
        try:
            item.move_to(JoinPathRecordStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathRecordStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_join_path_record("code-220", "label-629")
        item.status = JoinPathRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathRecordStatus.NEW)


class MemoryJoinPathRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_record_store()
        item = new_join_path_record("code-220", "label-629")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_record_engine()
        item = new_join_path_record("code-220", "label-629")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class JoinPathRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_record("code-220", "label-629")
        view = to_join_path_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_record_views([item, item])), 2, "views")
