"""Tests of lenient purpose window."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.window.lenient_purpose_window import (
    LenientPurposeWindowStatus,
    default_lenient_purpose_window_engine,
    new_lenient_purpose_window,
    new_memory_lenient_purpose_window_store,
    to_lenient_purpose_window_view,
    to_lenient_purpose_window_views,
)


class LenientPurposeWindowTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_lenient_purpose_window("code-149", "label-629")
        self.assertEqual(item.status, LenientPurposeWindowStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_lenient_purpose_window("code-149", "label-629")
        try:
            item.move_to(LenientPurposeWindowStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientPurposeWindowStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_lenient_purpose_window("code-149", "label-629")
        item.status = LenientPurposeWindowStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LenientPurposeWindowStatus.PROPOSED)


class MemoryLenientPurposeWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_purpose_window_store()
        item = new_lenient_purpose_window("code-149", "label-629")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientPurposeWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_purpose_window_engine()
        item = new_lenient_purpose_window("code-149", "label-629")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientPurposeWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_purpose_window("code-149", "label-629")
        view = to_lenient_purpose_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_purpose_window_views([item, item])), 2, "views")
