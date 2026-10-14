"""Tests of capped chargeback notice."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.rule.capped_chargeback_notice import (
    CappedChargebackNoticeStatus,
    default_capped_chargeback_notice_engine,
    new_capped_chargeback_notice,
)
from acme_data.kit.flags import new_registry


class CappedChargebackNoticeTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_chargeback_notice("code-417", "label-777")
        self.assertEqual(item.status, CappedChargebackNoticeStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_capped_chargeback_notice("code-417", "label-777")
        try:
            item.move_to(CappedChargebackNoticeStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedChargebackNoticeStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_chargeback_notice("code-417", "label-777")
        item.status = CappedChargebackNoticeStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedChargebackNoticeStatus.PLANNED)


class CappedChargebackNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_chargeback_notice_engine(new_registry())
        item = new_capped_chargeback_notice("code-417", "label-777")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
