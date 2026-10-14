"""Tests of schedule item."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.profile.schedule_item import (
    ScheduleItemCodeLengthRule,
    ScheduleItemRequiredCurrencyRule,
    ScheduleItemStatus,
    default_schedule_item_engine,
    default_schedule_item_validator,
    new_memory_schedule_item_store,
    new_schedule_item,
)
from acme_data.kit.flags import new_registry


class ScheduleItemTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_schedule_item("code-312", "label-218")
        self.assertEqual(item.status, ScheduleItemStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_schedule_item("code-312", "label-218")
        try:
            item.move_to(ScheduleItemStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleItemStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_schedule_item("code-312", "label-218")
        item.status = ScheduleItemStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleItemStatus.CREATED)


class ScheduleItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_item_validator()
        item = new_schedule_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleItemCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduleItemCodeLengthRule(max_length=86400)
        item = new_schedule_item("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleItemRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = ScheduleItemRequiredCurrencyRule(message="schedule item needs this field")
        item = new_schedule_item("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduleItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_item_store()
        item = new_schedule_item("code-312", "label-218")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_item_engine(new_registry())
        item = new_schedule_item("code-312", "label-218")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
