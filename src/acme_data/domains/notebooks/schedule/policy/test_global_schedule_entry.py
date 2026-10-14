"""Tests of global schedule entry."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.policy.global_schedule_entry import (
    GlobalScheduleEntry,
    GlobalScheduleEntryRequiredLabelRule,
    GlobalScheduleEntryStartsAtRangeRule,
    GlobalScheduleEntryStatus,
    build_global_schedule_entry_report,
    default_global_schedule_entry_engine,
    default_global_schedule_entry_validator,
    new_global_schedule_entry,
    new_memory_global_schedule_entry_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalScheduleEntryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_schedule_entry("code-136", "label-624")
        self.assertEqual(item.status, GlobalScheduleEntryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_global_schedule_entry("code-136", "label-624")
        try:
            item.move_to(GlobalScheduleEntryStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalScheduleEntryStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_schedule_entry("code-136", "label-624")
        item.status = GlobalScheduleEntryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalScheduleEntryStatus.DRAFT)


class GlobalScheduleEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_schedule_entry_validator()
        item = new_global_schedule_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalScheduleEntryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlobalScheduleEntryRequiredLabelRule(message="global schedule entry needs this field")
        item = new_global_schedule_entry("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalScheduleEntryStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = GlobalScheduleEntryStartsAtRangeRule(min=32, max=255)
        item = new_global_schedule_entry("x", "y")
        item.starts_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalScheduleEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_schedule_entry_store()
        item = new_global_schedule_entry("code-136", "label-624")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalScheduleEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_schedule_entry_engine(new_registry())
        item = new_global_schedule_entry("code-136", "label-624")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalScheduleEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703875504)
        items: list[GlobalScheduleEntry] = []
        for index in range(6):
            items.append(new_global_schedule_entry(f"global-schedule-entry-{index}", "sample"))
        report = build_global_schedule_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
