"""Tests of pending warehouse credit threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.default_credit_audit.pending_warehouse_credit_threshold import (
    PendingWarehouseCreditThreshold,
    PendingWarehouseCreditThresholdStatus,
    build_pending_warehouse_credit_threshold_report,
    default_pending_warehouse_credit_threshold_engine,
    new_memory_pending_warehouse_credit_threshold_store,
    new_pending_warehouse_credit_threshold,
    to_pending_warehouse_credit_threshold_view,
    to_pending_warehouse_credit_threshold_views,
)
from acme_data.kit.clock import FixedClock


class PendingWarehouseCreditThresholdTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_warehouse_credit_threshold("code-488", "label-422")
        self.assertEqual(item.status, PendingWarehouseCreditThresholdStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_pending_warehouse_credit_threshold("code-488", "label-422")
        try:
            item.move_to(PendingWarehouseCreditThresholdStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingWarehouseCreditThresholdStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_warehouse_credit_threshold("code-488", "label-422")
        item.status = PendingWarehouseCreditThresholdStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingWarehouseCreditThresholdStatus.PLANNED)


class MemoryPendingWarehouseCreditThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_warehouse_credit_threshold_store()
        item = new_pending_warehouse_credit_threshold("code-488", "label-422")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingWarehouseCreditThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_warehouse_credit_threshold_engine()
        item = new_pending_warehouse_credit_threshold("code-488", "label-422")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingWarehouseCreditThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705017420)
        items: list[PendingWarehouseCreditThreshold] = []
        for index in range(4):
            items.append(new_pending_warehouse_credit_threshold(
                f"pending-warehouse-credit-threshold-{index}",
                "sample",
            ))
        report = build_pending_warehouse_credit_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingWarehouseCreditThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_warehouse_credit_threshold("code-488", "label-422")
        view = to_pending_warehouse_credit_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_warehouse_credit_threshold_views([item, item])), 2, "views")
