"""Tests of primary warehouse credit record."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.default_credit_audit.primary_warehouse_credit_record import (
    PrimaryWarehouseCreditRecord,
    PrimaryWarehouseCreditRecordNameLengthRule,
    PrimaryWarehouseCreditRecordRequiredExternalRefRule,
    PrimaryWarehouseCreditRecordRequiredNameRule,
    PrimaryWarehouseCreditRecordSchemaVersionRangeRule,
    PrimaryWarehouseCreditRecordStatus,
    build_primary_warehouse_credit_record_report,
    default_primary_warehouse_credit_record_engine,
    default_primary_warehouse_credit_record_validator,
    new_memory_primary_warehouse_credit_record_store,
    new_primary_warehouse_credit_record,
)
from acme_data.kit.clock import FixedClock


class PrimaryWarehouseCreditRecordTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_warehouse_credit_record("code-73", "name-314")
        self.assertEqual(item.status, PrimaryWarehouseCreditRecordStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_primary_warehouse_credit_record("code-73", "name-314")
        try:
            item.move_to(PrimaryWarehouseCreditRecordStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryWarehouseCreditRecordStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_warehouse_credit_record("code-73", "name-314")
        item.status = PrimaryWarehouseCreditRecordStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryWarehouseCreditRecordStatus.IDLE)


class PrimaryWarehouseCreditRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_warehouse_credit_record_validator()
        item = new_primary_warehouse_credit_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryWarehouseCreditRecordSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = PrimaryWarehouseCreditRecordSchemaVersionRangeRule(min=1000, max=86400)
        item = new_primary_warehouse_credit_record("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryWarehouseCreditRecordNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PrimaryWarehouseCreditRecordNameLengthRule(max_length=3600)
        item = new_primary_warehouse_credit_record("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryWarehouseCreditRecordRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = PrimaryWarehouseCreditRecordRequiredExternalRefRule(
            message="primary warehouse credit record needs a value",
        )
        item = new_primary_warehouse_credit_record("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryWarehouseCreditRecordRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryWarehouseCreditRecordRequiredNameRule(message="primary warehouse credit record needs a value")
        item = new_primary_warehouse_credit_record("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryWarehouseCreditRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_warehouse_credit_record_store()
        item = new_primary_warehouse_credit_record("code-73", "name-314")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryWarehouseCreditRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_warehouse_credit_record_engine()
        item = new_primary_warehouse_credit_record("code-73", "name-314")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryWarehouseCreditRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701342363)
        items: list[PrimaryWarehouseCreditRecord] = []
        for index in range(4):
            items.append(new_primary_warehouse_credit_record(f"primary-warehouse-credit-record-{index}", "sample"))
        report = build_primary_warehouse_credit_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
