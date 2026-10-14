"""Tests of lenient chargeback adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.digest.lenient_chargeback_adjustment import (
    LenientChargebackAdjustmentStatus,
    default_lenient_chargeback_adjustment_engine,
    new_lenient_chargeback_adjustment,
    new_memory_lenient_chargeback_adjustment_store,
    to_lenient_chargeback_adjustment_view,
    to_lenient_chargeback_adjustment_views,
)
from acme_data.kit.flags import new_registry


class LenientChargebackAdjustmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_chargeback_adjustment("code-596", "title-289")
        self.assertEqual(item.status, LenientChargebackAdjustmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_lenient_chargeback_adjustment("code-596", "title-289")
        try:
            item.move_to(LenientChargebackAdjustmentStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientChargebackAdjustmentStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_chargeback_adjustment("code-596", "title-289")
        item.status = LenientChargebackAdjustmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientChargebackAdjustmentStatus.REQUESTED)


class MemoryLenientChargebackAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_chargeback_adjustment_store()
        item = new_lenient_chargeback_adjustment("code-596", "title-289")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientChargebackAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_chargeback_adjustment_engine(new_registry())
        item = new_lenient_chargeback_adjustment("code-596", "title-289")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientChargebackAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_chargeback_adjustment("code-596", "title-289")
        view = to_lenient_chargeback_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_chargeback_adjustment_views([item, item])), 2, "views")
