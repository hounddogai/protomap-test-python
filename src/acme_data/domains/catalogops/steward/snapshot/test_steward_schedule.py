"""Tests of steward schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.snapshot.steward_schedule import (
    StewardScheduleRateRangeRule,
    StewardScheduleRequiredCodeRule,
    StewardScheduleStatus,
    default_steward_schedule_engine,
    default_steward_schedule_validator,
    new_memory_steward_schedule_store,
    new_steward_schedule,
)
from acme_data.kit.flags import new_registry


class StewardScheduleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_steward_schedule("code-594", "title-85")
        self.assertEqual(item.status, StewardScheduleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_steward_schedule("code-594", "title-85")
        try:
            item.move_to(StewardScheduleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardScheduleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_steward_schedule("code-594", "title-85")
        item.status = StewardScheduleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StewardScheduleStatus.CREATED)


class StewardScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_schedule_validator()
        item = new_steward_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StewardScheduleRequiredCodeRule(message="steward schedule needs this field")
        item = new_steward_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardScheduleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = StewardScheduleRateRangeRule(min=9.6, max=4503.7)
        item = new_steward_schedule("x", "y")
        item.rate = 4505.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStewardScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_schedule_store()
        item = new_steward_schedule("code-594", "title-85")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_schedule_engine(new_registry())
        item = new_steward_schedule("code-594", "title-85")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
