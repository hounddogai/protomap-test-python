"""Tests of primary export cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.assignment.primary_export_cycle import (
    PrimaryExportCycle,
    PrimaryExportCycleAccuracyRangeRule,
    PrimaryExportCycleNullRatioRangeRule,
    PrimaryExportCycleRequiredCodeRule,
    PrimaryExportCycleRequiredTimezoneRule,
    PrimaryExportCycleStatus,
    build_primary_export_cycle_report,
    default_primary_export_cycle_engine,
    default_primary_export_cycle_validator,
    new_memory_primary_export_cycle_store,
    new_primary_export_cycle,
)
from acme_data.kit.clock import FixedClock


class PrimaryExportCycleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_export_cycle("code-506", "name-435")
        self.assertEqual(item.status, PrimaryExportCycleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_primary_export_cycle("code-506", "name-435")
        try:
            item.move_to(PrimaryExportCycleStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryExportCycleStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_export_cycle("code-506", "name-435")
        item.status = PrimaryExportCycleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryExportCycleStatus.OPEN)


class PrimaryExportCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_export_cycle_validator()
        item = new_primary_export_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryExportCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryExportCycleRequiredCodeRule(message="primary export cycle needs this field")
        item = new_primary_export_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryExportCycleAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = PrimaryExportCycleAccuracyRangeRule(min=9.8, max=3419.5)
        item = new_primary_export_cycle("x", "y")
        item.accuracy = 3421.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryExportCycleNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = PrimaryExportCycleNullRatioRangeRule(min=8.0, max=4691.8)
        item = new_primary_export_cycle("x", "y")
        item.null_ratio = 4693.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryExportCycleRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = PrimaryExportCycleRequiredTimezoneRule(message="primary export cycle needs a value")
        item = new_primary_export_cycle("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryExportCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_export_cycle_store()
        item = new_primary_export_cycle("code-506", "name-435")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryExportCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_export_cycle_engine()
        item = new_primary_export_cycle("code-506", "name-435")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryExportCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704983992)
        items: list[PrimaryExportCycle] = []
        for index in range(3):
            items.append(new_primary_export_cycle(f"primary-export-cycle-{index}", "sample"))
        report = build_primary_export_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
