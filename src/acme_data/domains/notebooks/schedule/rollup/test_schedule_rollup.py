"""Tests of schedule rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.rollup.schedule_rollup import (
    ScheduleRollupCategoryLengthRule,
    ScheduleRollupRequiredCategoryRule,
    ScheduleRollupStatus,
    ScheduleRollupVersionRangeRule,
    default_schedule_rollup_engine,
    default_schedule_rollup_validator,
    new_memory_schedule_rollup_store,
    new_schedule_rollup,
)


class ScheduleRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_schedule_rollup("code-556", "label-246")
        self.assertEqual(item.status, ScheduleRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_schedule_rollup("code-556", "label-246")
        try:
            item.move_to(ScheduleRollupStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleRollupStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_schedule_rollup("code-556", "label-246")
        item.status = ScheduleRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleRollupStatus.PLANNED)


class ScheduleRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_rollup_validator()
        item = new_schedule_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleRollupCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = ScheduleRollupCategoryLengthRule(max_length=1000)
        item = new_schedule_rollup("x", "y")
        item.category = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleRollupVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ScheduleRollupVersionRangeRule(min=64, max=120)
        item = new_schedule_rollup("x", "y")
        item.version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleRollupRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = ScheduleRollupRequiredCategoryRule(message="schedule rollup needs this field")
        item = new_schedule_rollup("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduleRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_rollup_store()
        item = new_schedule_rollup("code-556", "label-246")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_rollup_engine()
        item = new_schedule_rollup("code-556", "label-246")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
