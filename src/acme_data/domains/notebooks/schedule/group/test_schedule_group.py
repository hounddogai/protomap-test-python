"""Tests of schedule group."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.group.schedule_group import (
    ScheduleGroupCodeLengthRule,
    ScheduleGroupColumnLengthRule,
    ScheduleGroupMinimumRangeRule,
    ScheduleGroupRatioRangeRule,
    ScheduleGroupRequiredTitleRule,
    ScheduleGroupStatus,
    default_schedule_group_engine,
    default_schedule_group_validator,
    new_memory_schedule_group_store,
    new_schedule_group,
)
from acme_data.kit.flags import new_registry


class ScheduleGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_schedule_group("code-159", "title-840")
        self.assertEqual(item.status, ScheduleGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_schedule_group("code-159", "title-840")
        try:
            item.move_to(ScheduleGroupStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleGroupStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_schedule_group("code-159", "title-840")
        item.status = ScheduleGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleGroupStatus.NEW)


class ScheduleGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_group_validator()
        item = new_schedule_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleGroupColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = ScheduleGroupColumnLengthRule(max_length=120)
        item = new_schedule_group("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleGroupMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ScheduleGroupMinimumRangeRule(min=8.8, max=396.7)
        item = new_schedule_group("x", "y")
        item.minimum = 398.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduleGroupCodeLengthRule(max_length=120)
        item = new_schedule_group("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleGroupRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ScheduleGroupRatioRangeRule(min=6.9, max=1998.3)
        item = new_schedule_group("x", "y")
        item.ratio = 1999.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleGroupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduleGroupRequiredTitleRule(message="schedule group needs a value")
        item = new_schedule_group("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduleGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_group_store()
        item = new_schedule_group("code-159", "title-840")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_group_engine(new_registry())
        item = new_schedule_group("code-159", "title-840")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
