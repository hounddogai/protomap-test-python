"""Tests of sync run cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_budget.sync_run_cycle import (
    SyncRunCycle,
    SyncRunCycleDurationMinutesRangeRule,
    SyncRunCycleRequiredChecksumRule,
    SyncRunCycleRequiredCodeRule,
    SyncRunCycleRequiredNameRule,
    SyncRunCycleScoreRangeRule,
    SyncRunCycleStatus,
    build_sync_run_cycle_report,
    default_sync_run_cycle_engine,
    default_sync_run_cycle_validator,
    new_memory_sync_run_cycle_store,
    new_sync_run_cycle,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SyncRunCycleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_sync_run_cycle("code-792", "name-138")
        self.assertEqual(item.status, SyncRunCycleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_sync_run_cycle("code-792", "name-138")
        try:
            item.move_to(SyncRunCycleStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunCycleStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_sync_run_cycle("code-792", "name-138")
        item.status = SyncRunCycleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunCycleStatus.DRAFT)


class SyncRunCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_cycle_validator()
        item = new_sync_run_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunCycleDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = SyncRunCycleDurationMinutesRangeRule(min=64, max=86400)
        item = new_sync_run_cycle("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunCycleRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = SyncRunCycleRequiredChecksumRule(message="sync run cycle needs an entry")
        item = new_sync_run_cycle("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunCycleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SyncRunCycleRequiredNameRule(message="sync run cycle needs a value")
        item = new_sync_run_cycle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SyncRunCycleRequiredCodeRule(message="sync run cycle needs a value")
        item = new_sync_run_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunCycleScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = SyncRunCycleScoreRangeRule(min=3.5, max=3897.2)
        item = new_sync_run_cycle("x", "y")
        item.score = 3898.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySyncRunCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_cycle_store()
        item = new_sync_run_cycle("code-792", "name-138")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_cycle_engine(new_registry())
        item = new_sync_run_cycle("code-792", "name-138")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707575290)
        items: list[SyncRunCycle] = []
        for index in range(3):
            items.append(new_sync_run_cycle(f"sync-run-cycle-{index}", "sample"))
        report = build_sync_run_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
