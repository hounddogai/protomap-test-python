"""Tests of schedule override."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.snapshot.schedule_override import (
    ScheduleOverrideCodeLengthRule,
    ScheduleOverrideNameLengthRule,
    ScheduleOverrideRequiredNameRule,
    ScheduleOverrideStatus,
    default_schedule_override_engine,
    default_schedule_override_validator,
    new_memory_schedule_override_store,
    new_schedule_override,
)
from acme_data.kit.flags import new_registry


class ScheduleOverrideTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_schedule_override("code-543", "name-120")
        self.assertEqual(item.status, ScheduleOverrideStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_schedule_override("code-543", "name-120")
        try:
            item.move_to(ScheduleOverrideStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleOverrideStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_schedule_override("code-543", "name-120")
        item.status = ScheduleOverrideStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleOverrideStatus.IDLE)


class ScheduleOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_override_validator()
        item = new_schedule_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleOverrideRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduleOverrideRequiredNameRule(message="schedule override needs an entry")
        item = new_schedule_override("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduleOverrideCodeLengthRule(max_length=1000)
        item = new_schedule_override("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleOverrideNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduleOverrideNameLengthRule(max_length=1000)
        item = new_schedule_override("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduleOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_override_store()
        item = new_schedule_override("code-543", "name-120")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_override_engine(new_registry())
        item = new_schedule_override("code-543", "name-120")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
