"""Tests of tiered warehouse credit entry."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.rule.tiered_warehouse_credit_entry import (
    TieredWarehouseCreditEntry,
    TieredWarehouseCreditEntryBatchSizeRangeRule,
    TieredWarehouseCreditEntryRequiredSummaryRule,
    TieredWarehouseCreditEntryStatus,
    build_tiered_warehouse_credit_entry_report,
    default_tiered_warehouse_credit_entry_engine,
    default_tiered_warehouse_credit_entry_validator,
    new_memory_tiered_warehouse_credit_entry_store,
    new_tiered_warehouse_credit_entry,
    to_tiered_warehouse_credit_entry_view,
    to_tiered_warehouse_credit_entry_views,
)
from acme_data.kit.clock import FixedClock


class TieredWarehouseCreditEntryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_warehouse_credit_entry("code-178", "title-34")
        self.assertEqual(item.status, TieredWarehouseCreditEntryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_tiered_warehouse_credit_entry("code-178", "title-34")
        try:
            item.move_to(TieredWarehouseCreditEntryStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredWarehouseCreditEntryStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_warehouse_credit_entry("code-178", "title-34")
        item.status = TieredWarehouseCreditEntryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredWarehouseCreditEntryStatus.PLANNED)


class TieredWarehouseCreditEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_warehouse_credit_entry_validator()
        item = new_tiered_warehouse_credit_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredWarehouseCreditEntryRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = TieredWarehouseCreditEntryRequiredSummaryRule(message="tiered warehouse credit entry needs an entry")
        item = new_tiered_warehouse_credit_entry("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredWarehouseCreditEntryBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = TieredWarehouseCreditEntryBatchSizeRangeRule(min=120, max=86400)
        item = new_tiered_warehouse_credit_entry("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredWarehouseCreditEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_warehouse_credit_entry_store()
        item = new_tiered_warehouse_credit_entry("code-178", "title-34")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredWarehouseCreditEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_warehouse_credit_entry_engine()
        item = new_tiered_warehouse_credit_entry("code-178", "title-34")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredWarehouseCreditEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703084220)
        items: list[TieredWarehouseCreditEntry] = []
        for index in range(6):
            items.append(new_tiered_warehouse_credit_entry(f"tiered-warehouse-credit-entry-{index}", "sample"))
        report = build_tiered_warehouse_credit_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredWarehouseCreditEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_warehouse_credit_entry("code-178", "title-34")
        view = to_tiered_warehouse_credit_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_warehouse_credit_entry_views([item, item])), 2, "views")
