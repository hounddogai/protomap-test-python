"""Tests of strict steward adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.template.strict_steward_adjustment import (
    StrictStewardAdjustmentStatus,
    default_strict_steward_adjustment_engine,
    new_memory_strict_steward_adjustment_store,
    new_strict_steward_adjustment,
    to_strict_steward_adjustment_view,
    to_strict_steward_adjustment_views,
)
from acme_data.kit.flags import new_registry


class StrictStewardAdjustmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_strict_steward_adjustment("code-909", "name-802")
        self.assertEqual(item.status, StrictStewardAdjustmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_strict_steward_adjustment("code-909", "name-802")
        try:
            item.move_to(StrictStewardAdjustmentStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictStewardAdjustmentStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_strict_steward_adjustment("code-909", "name-802")
        item.status = StrictStewardAdjustmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StrictStewardAdjustmentStatus.IDLE)


class MemoryStrictStewardAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_steward_adjustment_store()
        item = new_strict_steward_adjustment("code-909", "name-802")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictStewardAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_steward_adjustment_engine(new_registry())
        item = new_strict_steward_adjustment("code-909", "name-802")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictStewardAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_steward_adjustment("code-909", "name-802")
        view = to_strict_steward_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_steward_adjustment_views([item, item])), 2, "views")
