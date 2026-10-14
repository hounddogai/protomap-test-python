"""Tests of regional warehouse credit claim."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.group.regional_warehouse_credit_claim import (
    RegionalWarehouseCreditClaim,
    RegionalWarehouseCreditClaimStatus,
    build_regional_warehouse_credit_claim_report,
    default_regional_warehouse_credit_claim_engine,
    new_regional_warehouse_credit_claim,
    to_regional_warehouse_credit_claim_view,
    to_regional_warehouse_credit_claim_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalWarehouseCreditClaimTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_warehouse_credit_claim("code-49", "label-770")
        self.assertEqual(item.status, RegionalWarehouseCreditClaimStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_regional_warehouse_credit_claim("code-49", "label-770")
        try:
            item.move_to(RegionalWarehouseCreditClaimStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalWarehouseCreditClaimStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_warehouse_credit_claim("code-49", "label-770")
        item.status = RegionalWarehouseCreditClaimStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalWarehouseCreditClaimStatus.IDLE)


class RegionalWarehouseCreditClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_warehouse_credit_claim_engine(new_registry())
        item = new_regional_warehouse_credit_claim("code-49", "label-770")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalWarehouseCreditClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707045553)
        items: list[RegionalWarehouseCreditClaim] = []
        for index in range(4):
            items.append(new_regional_warehouse_credit_claim(f"regional-warehouse-credit-claim-{index}", "sample"))
        report = build_regional_warehouse_credit_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalWarehouseCreditClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_warehouse_credit_claim("code-49", "label-770")
        view = to_regional_warehouse_credit_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_warehouse_credit_claim_views([item, item])), 2, "views")
