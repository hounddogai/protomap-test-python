"""Tests of tiered cell run preference."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.checkpoint.tiered_cell_run_preference import (
    TieredCellRunPreferenceStatus,
    default_tiered_cell_run_preference_engine,
    new_tiered_cell_run_preference,
    to_tiered_cell_run_preference_view,
    to_tiered_cell_run_preference_views,
)


class TieredCellRunPreferenceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_cell_run_preference("code-288", "title-778")
        self.assertEqual(item.status, TieredCellRunPreferenceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_tiered_cell_run_preference("code-288", "title-778")
        try:
            item.move_to(TieredCellRunPreferenceStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredCellRunPreferenceStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_cell_run_preference("code-288", "title-778")
        item.status = TieredCellRunPreferenceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredCellRunPreferenceStatus.CREATED)


class TieredCellRunPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_cell_run_preference_engine()
        item = new_tiered_cell_run_preference("code-288", "title-778")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredCellRunPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_cell_run_preference("code-288", "title-778")
        view = to_tiered_cell_run_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_cell_run_preference_views([item, item])), 2, "views")
