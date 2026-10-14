"""Tests of parameter slot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.threshold.parameter_slot import (
    ParameterSlotStatus,
    new_memory_parameter_slot_store,
    new_parameter_slot,
    to_parameter_slot_view,
    to_parameter_slot_views,
)


class ParameterSlotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_parameter_slot("code-81", "label-826")
        self.assertEqual(item.status, ParameterSlotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_parameter_slot("code-81", "label-826")
        try:
            item.move_to(ParameterSlotStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterSlotStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_parameter_slot("code-81", "label-826")
        item.status = ParameterSlotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ParameterSlotStatus.REQUESTED)


class MemoryParameterSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_slot_store()
        item = new_parameter_slot("code-81", "label-826")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_slot("code-81", "label-826")
        view = to_parameter_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_slot_views([item, item])), 2, "views")
