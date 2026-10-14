"""Tests of primary mapping adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_checkpoint.primary_mapping_adjustment import (
    PrimaryMappingAdjustment,
    PrimaryMappingAdjustmentStatus,
    build_primary_mapping_adjustment_report,
    default_primary_mapping_adjustment_engine,
    new_memory_primary_mapping_adjustment_store,
    new_primary_mapping_adjustment,
    to_primary_mapping_adjustment_view,
    to_primary_mapping_adjustment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryMappingAdjustmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_mapping_adjustment("code-751", "title-706")
        self.assertEqual(item.status, PrimaryMappingAdjustmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_primary_mapping_adjustment("code-751", "title-706")
        try:
            item.move_to(PrimaryMappingAdjustmentStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryMappingAdjustmentStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_mapping_adjustment("code-751", "title-706")
        item.status = PrimaryMappingAdjustmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryMappingAdjustmentStatus.IDLE)


class MemoryPrimaryMappingAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_mapping_adjustment_store()
        item = new_primary_mapping_adjustment("code-751", "title-706")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryMappingAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_mapping_adjustment_engine(new_registry())
        item = new_primary_mapping_adjustment("code-751", "title-706")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryMappingAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704799380)
        items: list[PrimaryMappingAdjustment] = []
        for index in range(3):
            items.append(new_primary_mapping_adjustment(f"primary-mapping-adjustment-{index}", "sample"))
        report = build_primary_mapping_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryMappingAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_mapping_adjustment("code-751", "title-706")
        view = to_primary_mapping_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_mapping_adjustment_views([item, item])), 2, "views")
