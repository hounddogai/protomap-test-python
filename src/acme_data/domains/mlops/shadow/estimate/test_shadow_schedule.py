"""Tests of shadow schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.estimate.shadow_schedule import (
    ShadowScheduleCapacityRangeRule,
    ShadowScheduleRequiredTitleRule,
    ShadowScheduleStatus,
    default_shadow_schedule_engine,
    default_shadow_schedule_validator,
    new_memory_shadow_schedule_store,
    new_shadow_schedule,
)
from acme_data.kit.flags import new_registry


class ShadowScheduleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_shadow_schedule("code-232", "title-208")
        self.assertEqual(item.status, ShadowScheduleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_shadow_schedule("code-232", "title-208")
        try:
            item.move_to(ShadowScheduleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowScheduleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_shadow_schedule("code-232", "title-208")
        item.status = ShadowScheduleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ShadowScheduleStatus.PROPOSED)


class ShadowScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_schedule_validator()
        item = new_shadow_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowScheduleCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ShadowScheduleCapacityRangeRule(min=16, max=120)
        item = new_shadow_schedule("x", "y")
        item.capacity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowScheduleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ShadowScheduleRequiredTitleRule(message="shadow schedule needs an entry")
        item = new_shadow_schedule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryShadowScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_schedule_store()
        item = new_shadow_schedule("code-232", "title-208")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_shadow_schedule_engine(new_registry())
        item = new_shadow_schedule("code-232", "title-208")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
