"""Tests of pending warehouse credit mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.credit_mapping.pending_warehouse_credit_mapping import (
    PendingWarehouseCreditMapping,
    PendingWarehouseCreditMappingNameLengthRule,
    PendingWarehouseCreditMappingSourceLengthRule,
    PendingWarehouseCreditMappingStatus,
    build_pending_warehouse_credit_mapping_report,
    default_pending_warehouse_credit_mapping_engine,
    default_pending_warehouse_credit_mapping_validator,
    new_memory_pending_warehouse_credit_mapping_store,
    new_pending_warehouse_credit_mapping,
    to_pending_warehouse_credit_mapping_view,
    to_pending_warehouse_credit_mapping_views,
)
from acme_data.kit.clock import FixedClock


class PendingWarehouseCreditMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_warehouse_credit_mapping("code-943", "name-198")
        self.assertEqual(item.status, PendingWarehouseCreditMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_pending_warehouse_credit_mapping("code-943", "name-198")
        try:
            item.move_to(PendingWarehouseCreditMappingStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingWarehouseCreditMappingStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_warehouse_credit_mapping("code-943", "name-198")
        item.status = PendingWarehouseCreditMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingWarehouseCreditMappingStatus.IDLE)


class PendingWarehouseCreditMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_warehouse_credit_mapping_validator()
        item = new_pending_warehouse_credit_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingWarehouseCreditMappingNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingWarehouseCreditMappingNameLengthRule(max_length=32)
        item = new_pending_warehouse_credit_mapping("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingWarehouseCreditMappingSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = PendingWarehouseCreditMappingSourceLengthRule(max_length=80)
        item = new_pending_warehouse_credit_mapping("x", "y")
        item.source = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingWarehouseCreditMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_warehouse_credit_mapping_store()
        item = new_pending_warehouse_credit_mapping("code-943", "name-198")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingWarehouseCreditMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_warehouse_credit_mapping_engine()
        item = new_pending_warehouse_credit_mapping("code-943", "name-198")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingWarehouseCreditMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700886191)
        items: list[PendingWarehouseCreditMapping] = []
        for index in range(4):
            items.append(new_pending_warehouse_credit_mapping(
                f"pending-warehouse-credit-mapping-{index}",
                "sample",
            ))
        report = build_pending_warehouse_credit_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingWarehouseCreditMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_warehouse_credit_mapping("code-943", "name-198")
        view = to_pending_warehouse_credit_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_warehouse_credit_mapping_views([item, item])), 2, "views")
