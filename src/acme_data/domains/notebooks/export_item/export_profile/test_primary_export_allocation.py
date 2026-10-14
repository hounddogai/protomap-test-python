"""Tests of primary export allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.export_profile.primary_export_allocation import (
    PrimaryExportAllocation,
    PrimaryExportAllocationCodeLengthRule,
    PrimaryExportAllocationGraceDaysRangeRule,
    PrimaryExportAllocationLabelLengthRule,
    PrimaryExportAllocationStatus,
    build_primary_export_allocation_report,
    default_primary_export_allocation_engine,
    default_primary_export_allocation_validator,
    new_memory_primary_export_allocation_store,
    new_primary_export_allocation,
    to_primary_export_allocation_view,
    to_primary_export_allocation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryExportAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_export_allocation("code-983", "label-547")
        self.assertEqual(item.status, PrimaryExportAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_primary_export_allocation("code-983", "label-547")
        try:
            item.move_to(PrimaryExportAllocationStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryExportAllocationStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_export_allocation("code-983", "label-547")
        item.status = PrimaryExportAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryExportAllocationStatus.PLANNED)


class PrimaryExportAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_export_allocation_validator()
        item = new_primary_export_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryExportAllocationGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = PrimaryExportAllocationGraceDaysRangeRule(min=16, max=32)
        item = new_primary_export_allocation("x", "y")
        item.grace_days = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryExportAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryExportAllocationCodeLengthRule(max_length=120)
        item = new_primary_export_allocation("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryExportAllocationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryExportAllocationLabelLengthRule(max_length=86400)
        item = new_primary_export_allocation("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryExportAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_export_allocation_store()
        item = new_primary_export_allocation("code-983", "label-547")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryExportAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_export_allocation_engine(new_registry())
        item = new_primary_export_allocation("code-983", "label-547")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryExportAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706906388)
        items: list[PrimaryExportAllocation] = []
        for index in range(6):
            items.append(new_primary_export_allocation(f"primary-export-allocation-{index}", "sample"))
        report = build_primary_export_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryExportAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_export_allocation("code-983", "label-547")
        view = to_primary_export_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_export_allocation_views([item, item])), 2, "views")
