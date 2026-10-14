"""Tests of global chargeback cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.chargeback_baseline.global_chargeback_cycle import (
    GlobalChargebackCycleStatus,
    default_global_chargeback_cycle_engine,
    new_global_chargeback_cycle,
    to_global_chargeback_cycle_view,
    to_global_chargeback_cycle_views,
)
from acme_data.kit.flags import new_registry


class GlobalChargebackCycleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_chargeback_cycle("code-196", "name-166")
        self.assertEqual(item.status, GlobalChargebackCycleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_global_chargeback_cycle("code-196", "name-166")
        try:
            item.move_to(GlobalChargebackCycleStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalChargebackCycleStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_chargeback_cycle("code-196", "name-166")
        item.status = GlobalChargebackCycleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalChargebackCycleStatus.DRAFT)


class GlobalChargebackCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_chargeback_cycle_engine(new_registry())
        item = new_global_chargeback_cycle("code-196", "name-166")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalChargebackCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_chargeback_cycle("code-196", "name-166")
        view = to_global_chargeback_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_chargeback_cycle_views([item, item])), 2, "views")
