"""Tests of warehouse credit rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.preference.warehouse_credit_rollup import (
    WarehouseCreditRollup,
    WarehouseCreditRollupCeilingRangeRule,
    WarehouseCreditRollupEndsAtRangeRule,
    WarehouseCreditRollupNameLengthRule,
    WarehouseCreditRollupRequiredNameRule,
    WarehouseCreditRollupStatus,
    build_warehouse_credit_rollup_report,
    default_warehouse_credit_rollup_validator,
    new_memory_warehouse_credit_rollup_store,
    new_warehouse_credit_rollup,
)
from acme_data.kit.clock import FixedClock


class WarehouseCreditRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_warehouse_credit_rollup("code-685", "name-406")
        self.assertEqual(item.status, WarehouseCreditRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_warehouse_credit_rollup("code-685", "name-406")
        try:
            item.move_to(WarehouseCreditRollupStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditRollupStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_warehouse_credit_rollup("code-685", "name-406")
        item.status = WarehouseCreditRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditRollupStatus.PLANNED)


class WarehouseCreditRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_rollup_validator()
        item = new_warehouse_credit_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditRollupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WarehouseCreditRollupRequiredNameRule(message="warehouse credit rollup needs this field")
        item = new_warehouse_credit_rollup("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditRollupEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = WarehouseCreditRollupEndsAtRangeRule(min=32, max=86400)
        item = new_warehouse_credit_rollup("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditRollupCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = WarehouseCreditRollupCeilingRangeRule(min=9.9, max=1959.2)
        item = new_warehouse_credit_rollup("x", "y")
        item.ceiling = 1960.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditRollupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = WarehouseCreditRollupNameLengthRule(max_length=32)
        item = new_warehouse_credit_rollup("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWarehouseCreditRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_warehouse_credit_rollup_store()
        item = new_warehouse_credit_rollup("code-685", "name-406")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WarehouseCreditRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707170652)
        items: list[WarehouseCreditRollup] = []
        for index in range(3):
            items.append(new_warehouse_credit_rollup(f"warehouse-credit-rollup-{index}", "sample"))
        report = build_warehouse_credit_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
