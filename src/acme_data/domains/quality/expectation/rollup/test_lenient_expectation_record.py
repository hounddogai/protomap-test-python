"""Tests of lenient expectation record."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.rollup.lenient_expectation_record import (
    LenientExpectationRecordStatus,
    new_lenient_expectation_record,
    new_memory_lenient_expectation_record_store,
    to_lenient_expectation_record_view,
    to_lenient_expectation_record_views,
)


class LenientExpectationRecordTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_expectation_record("code-605", "label-160")
        self.assertEqual(item.status, LenientExpectationRecordStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_lenient_expectation_record("code-605", "label-160")
        try:
            item.move_to(LenientExpectationRecordStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientExpectationRecordStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_expectation_record("code-605", "label-160")
        item.status = LenientExpectationRecordStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientExpectationRecordStatus.DRAFT)


class MemoryLenientExpectationRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_expectation_record_store()
        item = new_lenient_expectation_record("code-605", "label-160")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientExpectationRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_expectation_record("code-605", "label-160")
        view = to_lenient_expectation_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_expectation_record_views([item, item])), 2, "views")
