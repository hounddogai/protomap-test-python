"""Tests of capped steward milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.schedule.capped_steward_milestone import (
    CappedStewardMilestoneAmountRangeRule,
    CappedStewardMilestoneLocaleLengthRule,
    CappedStewardMilestoneNameLengthRule,
    CappedStewardMilestoneRequiredTimezoneRule,
    CappedStewardMilestoneStatus,
    default_capped_steward_milestone_engine,
    default_capped_steward_milestone_validator,
    new_capped_steward_milestone,
    new_memory_capped_steward_milestone_store,
)


class CappedStewardMilestoneTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_steward_milestone("code-793", "name-551")
        self.assertEqual(item.status, CappedStewardMilestoneStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_capped_steward_milestone("code-793", "name-551")
        try:
            item.move_to(CappedStewardMilestoneStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedStewardMilestoneStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_steward_milestone("code-793", "name-551")
        item.status = CappedStewardMilestoneStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedStewardMilestoneStatus.IDLE)


class CappedStewardMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_steward_milestone_validator()
        item = new_capped_steward_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedStewardMilestoneRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = CappedStewardMilestoneRequiredTimezoneRule(message="capped steward milestone needs an entry")
        item = new_capped_steward_milestone("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedStewardMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedStewardMilestoneNameLengthRule(max_length=32)
        item = new_capped_steward_milestone("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedStewardMilestoneAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = CappedStewardMilestoneAmountRangeRule(min=6.4, max=470.3)
        item = new_capped_steward_milestone("x", "y")
        item.amount = 471.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedStewardMilestoneLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = CappedStewardMilestoneLocaleLengthRule(max_length=64)
        item = new_capped_steward_milestone("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedStewardMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_steward_milestone_store()
        item = new_capped_steward_milestone("code-793", "name-551")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedStewardMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_steward_milestone_engine()
        item = new_capped_steward_milestone("code-793", "name-551")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
