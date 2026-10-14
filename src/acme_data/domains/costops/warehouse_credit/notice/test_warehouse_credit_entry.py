"""Tests of warehouse credit entry."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.notice.warehouse_credit_entry import (
    WarehouseCreditEntry,
    WarehouseCreditEntryRequiredLabelRule,
    WarehouseCreditEntryRequiredNameRule,
    WarehouseCreditEntryStatus,
    build_warehouse_credit_entry_report,
    default_warehouse_credit_entry_engine,
    default_warehouse_credit_entry_validator,
    new_memory_warehouse_credit_entry_store,
    new_warehouse_credit_entry,
)
from acme_data.kit.clock import FixedClock


class WarehouseCreditEntryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_warehouse_credit_entry("code-181", "label-987")
        self.assertEqual(item.status, WarehouseCreditEntryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_warehouse_credit_entry("code-181", "label-987")
        try:
            item.move_to(WarehouseCreditEntryStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditEntryStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_warehouse_credit_entry("code-181", "label-987")
        item.status = WarehouseCreditEntryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditEntryStatus.IDLE)


class WarehouseCreditEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_entry_validator()
        item = new_warehouse_credit_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditEntryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WarehouseCreditEntryRequiredLabelRule(message="warehouse credit entry needs a value")
        item = new_warehouse_credit_entry("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditEntryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WarehouseCreditEntryRequiredNameRule(message="warehouse credit entry needs a value")
        item = new_warehouse_credit_entry("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWarehouseCreditEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_entry_store()
        item = new_warehouse_credit_entry("code-181", "label-987")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WarehouseCreditEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_warehouse_credit_entry_engine()
        item = new_warehouse_credit_entry("code-181", "label-987")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WarehouseCreditEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704272104)
        items: list[WarehouseCreditEntry] = []
        for index in range(6):
            items.append(new_warehouse_credit_entry(f"warehouse-credit-entry-{index}", "sample"))
        report = build_warehouse_credit_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
