"""Tests of view exception."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_batch.view_exception import (
    ViewExceptionStatus,
    new_memory_view_exception_store,
    new_view_exception,
)


class ViewExceptionTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_view_exception("code-876", "label-873")
        self.assertEqual(item.status, ViewExceptionStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_view_exception("code-876", "label-873")
        try:
            item.move_to(ViewExceptionStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewExceptionStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_view_exception("code-876", "label-873")
        item.status = ViewExceptionStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ViewExceptionStatus.CREATED)


class MemoryViewExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_exception_store()
        item = new_view_exception("code-876", "label-873")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
