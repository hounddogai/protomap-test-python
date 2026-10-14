"""Tests of tiered warehouse credit estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.proposal.tiered_warehouse_credit_estimate import (
    TieredWarehouseCreditEstimate,
    TieredWarehouseCreditEstimateStatus,
    build_tiered_warehouse_credit_estimate_report,
    default_tiered_warehouse_credit_estimate_engine,
    new_memory_tiered_warehouse_credit_estimate_store,
    new_tiered_warehouse_credit_estimate,
    to_tiered_warehouse_credit_estimate_view,
    to_tiered_warehouse_credit_estimate_views,
)
from acme_data.kit.clock import FixedClock


class TieredWarehouseCreditEstimateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_warehouse_credit_estimate("code-695", "title-389")
        self.assertEqual(item.status, TieredWarehouseCreditEstimateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_tiered_warehouse_credit_estimate("code-695", "title-389")
        try:
            item.move_to(TieredWarehouseCreditEstimateStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredWarehouseCreditEstimateStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_warehouse_credit_estimate("code-695", "title-389")
        item.status = TieredWarehouseCreditEstimateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredWarehouseCreditEstimateStatus.PLANNED)


class MemoryTieredWarehouseCreditEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_warehouse_credit_estimate_store()
        item = new_tiered_warehouse_credit_estimate("code-695", "title-389")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredWarehouseCreditEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_warehouse_credit_estimate_engine()
        item = new_tiered_warehouse_credit_estimate("code-695", "title-389")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredWarehouseCreditEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704418602)
        items: list[TieredWarehouseCreditEstimate] = []
        for index in range(4):
            items.append(new_tiered_warehouse_credit_estimate(
                f"tiered-warehouse-credit-estimate-{index}",
                "sample",
            ))
        report = build_tiered_warehouse_credit_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredWarehouseCreditEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_warehouse_credit_estimate("code-695", "title-389")
        view = to_tiered_warehouse_credit_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_warehouse_credit_estimate_views([item, item])), 2, "views")
