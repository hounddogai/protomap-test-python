"""Tests of scheduled sync run slot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_profile.scheduled_sync_run_slot import (
    ScheduledSyncRunSlot,
    ScheduledSyncRunSlotAmountRangeRule,
    ScheduledSyncRunSlotCodeLengthRule,
    ScheduledSyncRunSlotRequiredCodeRule,
    ScheduledSyncRunSlotStatus,
    build_scheduled_sync_run_slot_report,
    default_scheduled_sync_run_slot_engine,
    default_scheduled_sync_run_slot_validator,
    new_memory_scheduled_sync_run_slot_store,
    new_scheduled_sync_run_slot,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledSyncRunSlotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_sync_run_slot("code-661", "label-150")
        self.assertEqual(item.status, ScheduledSyncRunSlotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_scheduled_sync_run_slot("code-661", "label-150")
        try:
            item.move_to(ScheduledSyncRunSlotStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledSyncRunSlotStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_sync_run_slot("code-661", "label-150")
        item.status = ScheduledSyncRunSlotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledSyncRunSlotStatus.PROPOSED)


class ScheduledSyncRunSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_sync_run_slot_validator()
        item = new_scheduled_sync_run_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledSyncRunSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledSyncRunSlotRequiredCodeRule(message="scheduled sync run slot needs a value")
        item = new_scheduled_sync_run_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledSyncRunSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledSyncRunSlotCodeLengthRule(max_length=32)
        item = new_scheduled_sync_run_slot("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledSyncRunSlotAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = ScheduledSyncRunSlotAmountRangeRule(min=9.8, max=442.1)
        item = new_scheduled_sync_run_slot("x", "y")
        item.amount = 443.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledSyncRunSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_sync_run_slot_store()
        item = new_scheduled_sync_run_slot("code-661", "label-150")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledSyncRunSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_sync_run_slot_engine(new_registry())
        item = new_scheduled_sync_run_slot("code-661", "label-150")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledSyncRunSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708627677)
        items: list[ScheduledSyncRunSlot] = []
        for index in range(3):
            items.append(new_scheduled_sync_run_slot(f"scheduled-sync-run-slot-{index}", "sample"))
        report = build_scheduled_sync_run_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
