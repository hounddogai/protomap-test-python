"""Tests of capped export override."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.schedule.capped_export_override import (
    CappedExportOverrideStatus,
    default_capped_export_override_engine,
    new_capped_export_override,
    to_capped_export_override_view,
    to_capped_export_override_views,
)
from acme_data.kit.flags import new_registry


class CappedExportOverrideTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_export_override("code-612", "name-750")
        self.assertEqual(item.status, CappedExportOverrideStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_capped_export_override("code-612", "name-750")
        try:
            item.move_to(CappedExportOverrideStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedExportOverrideStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_export_override("code-612", "name-750")
        item.status = CappedExportOverrideStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedExportOverrideStatus.NEW)


class CappedExportOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_export_override_engine(new_registry())
        item = new_capped_export_override("code-612", "name-750")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedExportOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_export_override("code-612", "name-750")
        view = to_capped_export_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_export_override_views([item, item])), 2, "views")
