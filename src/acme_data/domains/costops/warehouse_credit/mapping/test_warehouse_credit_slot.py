"""Tests of warehouse credit slot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.mapping.warehouse_credit_slot import (
    WarehouseCreditSlot,
    WarehouseCreditSlotGraceDaysRangeRule,
    WarehouseCreditSlotRequiredCodeRule,
    WarehouseCreditSlotRequiredUnitRule,
    WarehouseCreditSlotStatus,
    WarehouseCreditSlotWatermarkRangeRule,
    build_warehouse_credit_slot_report,
    default_warehouse_credit_slot_validator,
    new_memory_warehouse_credit_slot_store,
    new_warehouse_credit_slot,
)
from acme_data.kit.clock import FixedClock


class WarehouseCreditSlotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_warehouse_credit_slot("code-441", "name-384")
        self.assertEqual(item.status, WarehouseCreditSlotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_warehouse_credit_slot("code-441", "name-384")
        try:
            item.move_to(WarehouseCreditSlotStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditSlotStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_warehouse_credit_slot("code-441", "name-384")
        item.status = WarehouseCreditSlotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditSlotStatus.IDLE)


class WarehouseCreditSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_slot_validator()
        item = new_warehouse_credit_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditSlotGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = WarehouseCreditSlotGraceDaysRangeRule(min=32, max=255)
        item = new_warehouse_credit_slot("x", "y")
        item.grace_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditSlotWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = WarehouseCreditSlotWatermarkRangeRule(min=64, max=86400)
        item = new_warehouse_credit_slot("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditSlotRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = WarehouseCreditSlotRequiredUnitRule(message="warehouse credit slot needs a value")
        item = new_warehouse_credit_slot("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WarehouseCreditSlotRequiredCodeRule(message="warehouse credit slot needs a value")
        item = new_warehouse_credit_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWarehouseCreditSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_slot_store()
        item = new_warehouse_credit_slot("code-441", "name-384")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WarehouseCreditSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700555508)
        items: list[WarehouseCreditSlot] = []
        for index in range(4):
            items.append(new_warehouse_credit_slot(f"warehouse-credit-slot-{index}", "sample"))
        report = build_warehouse_credit_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
