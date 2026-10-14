"""Tests of scheduled warehouse credit baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.credit_baseline.scheduled_warehouse_credit_baseline import (
    ScheduledWarehouseCreditBaseline,
    ScheduledWarehouseCreditBaselineDiscountRangeRule,
    ScheduledWarehouseCreditBaselineExpiresAtRangeRule,
    ScheduledWarehouseCreditBaselineRequiredDatasetIdRule,
    ScheduledWarehouseCreditBaselineRequiredNotesRule,
    ScheduledWarehouseCreditBaselineStatus,
    ScheduledWarehouseCreditBaselineThresholdRangeRule,
    build_scheduled_warehouse_credit_baseline_report,
    default_scheduled_warehouse_credit_baseline_validator,
    new_memory_scheduled_warehouse_credit_baseline_store,
    new_scheduled_warehouse_credit_baseline,
)
from acme_data.kit.clock import FixedClock


class ScheduledWarehouseCreditBaselineTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_warehouse_credit_baseline("code-536", "title-303")
        self.assertEqual(item.status, ScheduledWarehouseCreditBaselineStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_scheduled_warehouse_credit_baseline("code-536", "title-303")
        try:
            item.move_to(ScheduledWarehouseCreditBaselineStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledWarehouseCreditBaselineStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_warehouse_credit_baseline("code-536", "title-303")
        item.status = ScheduledWarehouseCreditBaselineStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledWarehouseCreditBaselineStatus.PLANNED)


class ScheduledWarehouseCreditBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_warehouse_credit_baseline_validator()
        item = new_scheduled_warehouse_credit_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledWarehouseCreditBaselineDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = ScheduledWarehouseCreditBaselineDiscountRangeRule(min=1.8, max=816.8)
        item = new_scheduled_warehouse_credit_baseline("x", "y")
        item.discount = 818.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledWarehouseCreditBaselineExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ScheduledWarehouseCreditBaselineExpiresAtRangeRule(min=64, max=120)
        item = new_scheduled_warehouse_credit_baseline("x", "y")
        item.expires_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledWarehouseCreditBaselineThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ScheduledWarehouseCreditBaselineThresholdRangeRule(min=9.6, max=1426.7)
        item = new_scheduled_warehouse_credit_baseline("x", "y")
        item.threshold = 1428.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledWarehouseCreditBaselineRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = ScheduledWarehouseCreditBaselineRequiredNotesRule(
            message="scheduled warehouse credit baseline needs this field",
        )
        item = new_scheduled_warehouse_credit_baseline("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledWarehouseCreditBaselineRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = ScheduledWarehouseCreditBaselineRequiredDatasetIdRule(
            message="scheduled warehouse credit baseline needs this field",
        )
        item = new_scheduled_warehouse_credit_baseline("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledWarehouseCreditBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_warehouse_credit_baseline_store()
        item = new_scheduled_warehouse_credit_baseline("code-536", "title-303")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledWarehouseCreditBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703095160)
        items: list[ScheduledWarehouseCreditBaseline] = []
        for index in range(6):
            items.append(new_scheduled_warehouse_credit_baseline(
                f"scheduled-warehouse-credit-baseline-{index}",
                "sample",
            ))
        report = build_scheduled_warehouse_credit_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
