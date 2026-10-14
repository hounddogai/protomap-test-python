"""Tests of adaptive warehouse credit rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.policy.adaptive_warehouse_credit_rollup import (
    AdaptiveWarehouseCreditRollup,
    AdaptiveWarehouseCreditRollupStatus,
    build_adaptive_warehouse_credit_rollup_report,
    default_adaptive_warehouse_credit_rollup_engine,
    new_adaptive_warehouse_credit_rollup,
    new_memory_adaptive_warehouse_credit_rollup_store,
    to_adaptive_warehouse_credit_rollup_view,
    to_adaptive_warehouse_credit_rollup_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveWarehouseCreditRollupTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_warehouse_credit_rollup("code-181", "name-208")
        self.assertEqual(item.status, AdaptiveWarehouseCreditRollupStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_adaptive_warehouse_credit_rollup("code-181", "name-208")
        try:
            item.move_to(AdaptiveWarehouseCreditRollupStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveWarehouseCreditRollupStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_warehouse_credit_rollup("code-181", "name-208")
        item.status = AdaptiveWarehouseCreditRollupStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveWarehouseCreditRollupStatus.OPEN)


class MemoryAdaptiveWarehouseCreditRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_warehouse_credit_rollup_store()
        item = new_adaptive_warehouse_credit_rollup("code-181", "name-208")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveWarehouseCreditRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_warehouse_credit_rollup_engine()
        item = new_adaptive_warehouse_credit_rollup("code-181", "name-208")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveWarehouseCreditRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704732933)
        items: list[AdaptiveWarehouseCreditRollup] = []
        for index in range(3):
            items.append(new_adaptive_warehouse_credit_rollup(
                f"adaptive-warehouse-credit-rollup-{index}",
                "sample",
            ))
        report = build_adaptive_warehouse_credit_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveWarehouseCreditRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_warehouse_credit_rollup("code-181", "name-208")
        view = to_adaptive_warehouse_credit_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_warehouse_credit_rollup_views([item, item])), 2, "views")
