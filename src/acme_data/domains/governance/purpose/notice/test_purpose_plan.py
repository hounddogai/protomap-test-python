"""Tests of purpose plan."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.notice.purpose_plan import (
    PurposePlanStatus,
    new_memory_purpose_plan_store,
    new_purpose_plan,
    to_purpose_plan_view,
    to_purpose_plan_views,
)


class PurposePlanTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_purpose_plan("code-185", "label-856")
        self.assertEqual(item.status, PurposePlanStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_purpose_plan("code-185", "label-856")
        try:
            item.move_to(PurposePlanStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposePlanStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_purpose_plan("code-185", "label-856")
        item.status = PurposePlanStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PurposePlanStatus.DRAFT)


class MemoryPurposePlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_plan_store()
        item = new_purpose_plan("code-185", "label-856")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposePlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_plan("code-185", "label-856")
        view = to_purpose_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_plan_views([item, item])), 2, "views")
