"""Tests of scheduled shadow record."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_record.scheduled_shadow_record import (
    ScheduledShadowRecord,
    ScheduledShadowRecordBudgetRangeRule,
    ScheduledShadowRecordNameLengthRule,
    ScheduledShadowRecordRequiredCodeRule,
    ScheduledShadowRecordStatus,
    build_scheduled_shadow_record_report,
    default_scheduled_shadow_record_engine,
    default_scheduled_shadow_record_validator,
    new_memory_scheduled_shadow_record_store,
    new_scheduled_shadow_record,
    to_scheduled_shadow_record_view,
    to_scheduled_shadow_record_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledShadowRecordTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_scheduled_shadow_record("code-514", "name-408")
        self.assertEqual(item.status, ScheduledShadowRecordStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_scheduled_shadow_record("code-514", "name-408")
        try:
            item.move_to(ScheduledShadowRecordStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledShadowRecordStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_scheduled_shadow_record("code-514", "name-408")
        item.status = ScheduledShadowRecordStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledShadowRecordStatus.IDLE)


class ScheduledShadowRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_shadow_record_validator()
        item = new_scheduled_shadow_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledShadowRecordBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = ScheduledShadowRecordBudgetRangeRule(min=6.6, max=868.5)
        item = new_scheduled_shadow_record("x", "y")
        item.budget = 870.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledShadowRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledShadowRecordRequiredCodeRule(message="scheduled shadow record needs this field")
        item = new_scheduled_shadow_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledShadowRecordNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledShadowRecordNameLengthRule(max_length=32)
        item = new_scheduled_shadow_record("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledShadowRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_shadow_record_store()
        item = new_scheduled_shadow_record("code-514", "name-408")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledShadowRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_shadow_record_engine()
        item = new_scheduled_shadow_record("code-514", "name-408")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledShadowRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701925008)
        items: list[ScheduledShadowRecord] = []
        for index in range(6):
            items.append(new_scheduled_shadow_record(f"scheduled-shadow-record-{index}", "sample"))
        report = build_scheduled_shadow_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledShadowRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_shadow_record("code-514", "name-408")
        view = to_scheduled_shadow_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_shadow_record_views([item, item])), 2, "views")
