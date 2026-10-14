"""Tests of pending measure template."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.claim.pending_measure_template import (
    PendingMeasureTemplateStatus,
    new_memory_pending_measure_template_store,
    new_pending_measure_template,
    to_pending_measure_template_view,
    to_pending_measure_template_views,
)


class PendingMeasureTemplateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_measure_template("code-636", "label-445")
        self.assertEqual(item.status, PendingMeasureTemplateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_pending_measure_template("code-636", "label-445")
        try:
            item.move_to(PendingMeasureTemplateStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingMeasureTemplateStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_measure_template("code-636", "label-445")
        item.status = PendingMeasureTemplateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingMeasureTemplateStatus.DRAFT)


class MemoryPendingMeasureTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_measure_template_store()
        item = new_pending_measure_template("code-636", "label-445")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingMeasureTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_measure_template("code-636", "label-445")
        view = to_pending_measure_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_measure_template_views([item, item])), 2, "views")
