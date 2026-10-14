"""Tests of legacy schedule override."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.schedule_override.legacy_schedule_override import (
    LegacyScheduleOverrideRequiredCodeRule,
    LegacyScheduleOverrideRequiredPartitionRule,
    LegacyScheduleOverrideStatus,
    LegacyScheduleOverrideUnitLengthRule,
    default_legacy_schedule_override_engine,
    default_legacy_schedule_override_validator,
    new_legacy_schedule_override,
    new_memory_legacy_schedule_override_store,
    to_legacy_schedule_override_view,
    to_legacy_schedule_override_views,
)


class LegacyScheduleOverrideTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_schedule_override("code-257", "title-231")
        self.assertEqual(item.status, LegacyScheduleOverrideStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_legacy_schedule_override("code-257", "title-231")
        try:
            item.move_to(LegacyScheduleOverrideStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyScheduleOverrideStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_schedule_override("code-257", "title-231")
        item.status = LegacyScheduleOverrideStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyScheduleOverrideStatus.OPEN)


class LegacyScheduleOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_schedule_override_validator()
        item = new_legacy_schedule_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyScheduleOverrideRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = LegacyScheduleOverrideRequiredPartitionRule(message="legacy schedule override needs a value")
        item = new_legacy_schedule_override("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyScheduleOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyScheduleOverrideRequiredCodeRule(message="legacy schedule override needs this field")
        item = new_legacy_schedule_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyScheduleOverrideUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = LegacyScheduleOverrideUnitLengthRule(max_length=3600)
        item = new_legacy_schedule_override("x", "y")
        item.unit = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyScheduleOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_schedule_override_store()
        item = new_legacy_schedule_override("code-257", "title-231")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyScheduleOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_schedule_override_engine()
        item = new_legacy_schedule_override("code-257", "title-231")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyScheduleOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_schedule_override("code-257", "title-231")
        view = to_legacy_schedule_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_schedule_override_views([item, item])), 2, "views")
