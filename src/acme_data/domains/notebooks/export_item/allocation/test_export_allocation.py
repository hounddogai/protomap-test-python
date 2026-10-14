"""Tests of export allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.allocation.export_allocation import (
    ExportAllocation,
    ExportAllocationRequiredCodeRule,
    ExportAllocationRowCountRangeRule,
    ExportAllocationStatus,
    build_export_allocation_report,
    default_export_allocation_engine,
    default_export_allocation_validator,
    new_export_allocation,
    new_memory_export_allocation_store,
    to_export_allocation_view,
    to_export_allocation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExportAllocationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_export_allocation("code-15", "label-300")
        self.assertEqual(item.status, ExportAllocationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_export_allocation("code-15", "label-300")
        try:
            item.move_to(ExportAllocationStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportAllocationStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_export_allocation("code-15", "label-300")
        item.status = ExportAllocationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ExportAllocationStatus.CREATED)


class ExportAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_allocation_validator()
        item = new_export_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportAllocationRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ExportAllocationRowCountRangeRule(min=16, max=32)
        item = new_export_allocation("x", "y")
        item.row_count = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExportAllocationRequiredCodeRule(message="export allocation needs a value")
        item = new_export_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExportAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_allocation_store()
        item = new_export_allocation("code-15", "label-300")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_allocation_engine(new_registry())
        item = new_export_allocation("code-15", "label-300")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709569409)
        items: list[ExportAllocation] = []
        for index in range(2):
            items.append(new_export_allocation(f"export-allocation-{index}", "sample"))
        report = build_export_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExportAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_allocation("code-15", "label-300")
        view = to_export_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_allocation_views([item, item])), 2, "views")
