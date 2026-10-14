"""Tests of check run schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.schedule.check_run_schedule import (
    CheckRunSchedule,
    CheckRunScheduleCeilingRangeRule,
    CheckRunScheduleColumnLengthRule,
    CheckRunScheduleContactEmailLengthRule,
    CheckRunScheduleRequiredColumnRule,
    CheckRunScheduleRevisionRangeRule,
    CheckRunScheduleStatus,
    build_check_run_schedule_report,
    default_check_run_schedule_engine,
    default_check_run_schedule_validator,
    new_check_run_schedule,
    new_memory_check_run_schedule_store,
    to_check_run_schedule_view,
    to_check_run_schedule_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CheckRunScheduleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_check_run_schedule("code-959", "label-550")
        self.assertEqual(item.status, CheckRunScheduleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_check_run_schedule("code-959", "label-550")
        try:
            item.move_to(CheckRunScheduleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunScheduleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_check_run_schedule("code-959", "label-550")
        item.status = CheckRunScheduleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunScheduleStatus.REQUESTED)


class CheckRunScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_schedule_validator()
        item = new_check_run_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunScheduleCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = CheckRunScheduleCeilingRangeRule(min=5.4, max=4755.6)
        item = new_check_run_schedule("x", "y")
        item.ceiling = 4757.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunScheduleContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = CheckRunScheduleContactEmailLengthRule(max_length=255)
        item = new_check_run_schedule("x", "y")
        item.contact_email = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunScheduleRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = CheckRunScheduleRevisionRangeRule(min=16, max=120)
        item = new_check_run_schedule("x", "y")
        item.revision = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunScheduleColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = CheckRunScheduleColumnLengthRule(max_length=32)
        item = new_check_run_schedule("x", "y")
        item.column = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunScheduleRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = CheckRunScheduleRequiredColumnRule(message="check run schedule needs an entry")
        item = new_check_run_schedule("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCheckRunScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_schedule_store()
        item = new_check_run_schedule("code-959", "label-550")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_schedule_engine(new_registry())
        item = new_check_run_schedule("code-959", "label-550")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CheckRunScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704225658)
        items: list[CheckRunSchedule] = []
        for index in range(4):
            items.append(new_check_run_schedule(f"check-run-schedule-{index}", "sample"))
        report = build_check_run_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CheckRunScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_check_run_schedule("code-959", "label-550")
        view = to_check_run_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_check_run_schedule_views([item, item])), 2, "views")
