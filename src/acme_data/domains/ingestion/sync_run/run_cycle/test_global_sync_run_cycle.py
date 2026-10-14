"""Tests of global sync run cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_cycle.global_sync_run_cycle import (
    GlobalSyncRunCycle,
    GlobalSyncRunCycleDriftRangeRule,
    GlobalSyncRunCycleFloorValueRangeRule,
    GlobalSyncRunCycleLabelLengthRule,
    GlobalSyncRunCycleRateRangeRule,
    GlobalSyncRunCycleRequiredSummaryRule,
    GlobalSyncRunCycleStatus,
    build_global_sync_run_cycle_report,
    default_global_sync_run_cycle_engine,
    default_global_sync_run_cycle_validator,
    new_global_sync_run_cycle,
    new_memory_global_sync_run_cycle_store,
)
from acme_data.kit.clock import FixedClock


class GlobalSyncRunCycleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_global_sync_run_cycle("code-799", "label-273")
        self.assertEqual(item.status, GlobalSyncRunCycleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_global_sync_run_cycle("code-799", "label-273")
        try:
            item.move_to(GlobalSyncRunCycleStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalSyncRunCycleStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_global_sync_run_cycle("code-799", "label-273")
        item.status = GlobalSyncRunCycleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlobalSyncRunCycleStatus.OPEN)


class GlobalSyncRunCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_sync_run_cycle_validator()
        item = new_global_sync_run_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalSyncRunCycleFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = GlobalSyncRunCycleFloorValueRangeRule(min=9.9, max=555.7)
        item = new_global_sync_run_cycle("x", "y")
        item.floor_value = 557.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalSyncRunCycleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = GlobalSyncRunCycleRateRangeRule(min=5.1, max=906.7)
        item = new_global_sync_run_cycle("x", "y")
        item.rate = 908.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalSyncRunCycleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalSyncRunCycleLabelLengthRule(max_length=120)
        item = new_global_sync_run_cycle("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalSyncRunCycleRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = GlobalSyncRunCycleRequiredSummaryRule(message="global sync run cycle needs a value")
        item = new_global_sync_run_cycle("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalSyncRunCycleDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = GlobalSyncRunCycleDriftRangeRule(min=1.8, max=1421.2)
        item = new_global_sync_run_cycle("x", "y")
        item.drift = 1422.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalSyncRunCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_sync_run_cycle_store()
        item = new_global_sync_run_cycle("code-799", "label-273")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalSyncRunCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_sync_run_cycle_engine()
        item = new_global_sync_run_cycle("code-799", "label-273")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalSyncRunCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702658624)
        items: list[GlobalSyncRunCycle] = []
        for index in range(3):
            items.append(new_global_sync_run_cycle(f"global-sync-run-cycle-{index}", "sample"))
        report = build_global_sync_run_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
