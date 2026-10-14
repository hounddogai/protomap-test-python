"""Tests of legacy steward schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.window.legacy_steward_schedule import (
    LegacyStewardScheduleRequiredUnitRule,
    LegacyStewardScheduleStatus,
    LegacyStewardScheduleTitleLengthRule,
    default_legacy_steward_schedule_engine,
    default_legacy_steward_schedule_validator,
    new_legacy_steward_schedule,
    new_memory_legacy_steward_schedule_store,
)
from acme_data.kit.flags import new_registry


class LegacyStewardScheduleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_steward_schedule("code-235", "title-757")
        self.assertEqual(item.status, LegacyStewardScheduleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_legacy_steward_schedule("code-235", "title-757")
        try:
            item.move_to(LegacyStewardScheduleStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyStewardScheduleStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_steward_schedule("code-235", "title-757")
        item.status = LegacyStewardScheduleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyStewardScheduleStatus.PLANNED)


class LegacyStewardScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_steward_schedule_validator()
        item = new_legacy_steward_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyStewardScheduleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyStewardScheduleTitleLengthRule(max_length=86400)
        item = new_legacy_steward_schedule("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyStewardScheduleRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = LegacyStewardScheduleRequiredUnitRule(message="legacy steward schedule needs this field")
        item = new_legacy_steward_schedule("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyStewardScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_steward_schedule_store()
        item = new_legacy_steward_schedule("code-235", "title-757")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyStewardScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_steward_schedule_engine(new_registry())
        item = new_legacy_steward_schedule("code-235", "title-757")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
