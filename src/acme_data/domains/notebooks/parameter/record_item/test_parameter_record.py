"""Tests of parameter record."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.record_item.parameter_record import (
    ParameterRecordStatus,
    new_memory_parameter_record_store,
    new_parameter_record,
    to_parameter_record_view,
    to_parameter_record_views,
)


class ParameterRecordTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_parameter_record("code-635", "label-996")
        self.assertEqual(item.status, ParameterRecordStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_parameter_record("code-635", "label-996")
        try:
            item.move_to(ParameterRecordStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterRecordStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_parameter_record("code-635", "label-996")
        item.status = ParameterRecordStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ParameterRecordStatus.REQUESTED)


class MemoryParameterRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_record_store()
        item = new_parameter_record("code-635", "label-996")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_record("code-635", "label-996")
        view = to_parameter_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_record_views([item, item])), 2, "views")
