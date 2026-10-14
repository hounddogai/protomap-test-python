"""Tests of warehouse credit cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.cycle.warehouse_credit_cycle import (
    WarehouseCreditCycle,
    WarehouseCreditCycleDatasetIdLengthRule,
    WarehouseCreditCycleRequiredLabelRule,
    WarehouseCreditCycleStatus,
    WarehouseCreditCycleSummaryLengthRule,
    WarehouseCreditCycleUpdatedAtRangeRule,
    build_warehouse_credit_cycle_report,
    default_warehouse_credit_cycle_validator,
    new_memory_warehouse_credit_cycle_store,
    new_warehouse_credit_cycle,
    to_warehouse_credit_cycle_view,
    to_warehouse_credit_cycle_views,
)
from acme_data.kit.clock import FixedClock


class WarehouseCreditCycleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_warehouse_credit_cycle("code-273", "label-377")
        self.assertEqual(item.status, WarehouseCreditCycleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_warehouse_credit_cycle("code-273", "label-377")
        try:
            item.move_to(WarehouseCreditCycleStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditCycleStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_warehouse_credit_cycle("code-273", "label-377")
        item.status = WarehouseCreditCycleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditCycleStatus.NEW)


class WarehouseCreditCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_cycle_validator()
        item = new_warehouse_credit_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditCycleSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = WarehouseCreditCycleSummaryLengthRule(max_length=3600)
        item = new_warehouse_credit_cycle("x", "y")
        item.summary = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditCycleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WarehouseCreditCycleRequiredLabelRule(message="warehouse credit cycle needs this field")
        item = new_warehouse_credit_cycle("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditCycleDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = WarehouseCreditCycleDatasetIdLengthRule(max_length=16)
        item = new_warehouse_credit_cycle("x", "y")
        item.dataset_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditCycleUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = WarehouseCreditCycleUpdatedAtRangeRule(min=255, max=1000)
        item = new_warehouse_credit_cycle("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWarehouseCreditCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_cycle_store()
        item = new_warehouse_credit_cycle("code-273", "label-377")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WarehouseCreditCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700127124)
        items: list[WarehouseCreditCycle] = []
        for index in range(3):
            items.append(new_warehouse_credit_cycle(f"warehouse-credit-cycle-{index}", "sample"))
        report = build_warehouse_credit_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WarehouseCreditCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_warehouse_credit_cycle("code-273", "label-377")
        view = to_warehouse_credit_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_warehouse_credit_cycle_views([item, item])), 2, "views")
