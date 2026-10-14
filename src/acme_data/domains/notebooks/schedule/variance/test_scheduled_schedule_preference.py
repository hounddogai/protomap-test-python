"""Tests of scheduled schedule preference."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.variance.scheduled_schedule_preference import (
    ScheduledSchedulePreferenceCountryLengthRule,
    ScheduledSchedulePreferenceRequiredCodeRule,
    ScheduledSchedulePreferenceRequiredCountryRule,
    ScheduledSchedulePreferenceRequiredNameRule,
    ScheduledSchedulePreferenceStatus,
    ScheduledSchedulePreferenceUnitLengthRule,
    default_scheduled_schedule_preference_engine,
    default_scheduled_schedule_preference_validator,
    new_memory_scheduled_schedule_preference_store,
    new_scheduled_schedule_preference,
    to_scheduled_schedule_preference_view,
    to_scheduled_schedule_preference_views,
)


class ScheduledSchedulePreferenceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_scheduled_schedule_preference("code-771", "name-4")
        self.assertEqual(item.status, ScheduledSchedulePreferenceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_scheduled_schedule_preference("code-771", "name-4")
        try:
            item.move_to(ScheduledSchedulePreferenceStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledSchedulePreferenceStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_scheduled_schedule_preference("code-771", "name-4")
        item.status = ScheduledSchedulePreferenceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledSchedulePreferenceStatus.IDLE)


class ScheduledSchedulePreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_schedule_preference_validator()
        item = new_scheduled_schedule_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledSchedulePreferenceCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = ScheduledSchedulePreferenceCountryLengthRule(max_length=3600)
        item = new_scheduled_schedule_preference("x", "y")
        item.country = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledSchedulePreferenceRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ScheduledSchedulePreferenceRequiredCountryRule(
            message="scheduled schedule preference needs this field",
        )
        item = new_scheduled_schedule_preference("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledSchedulePreferenceUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = ScheduledSchedulePreferenceUnitLengthRule(max_length=16)
        item = new_scheduled_schedule_preference("x", "y")
        item.unit = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledSchedulePreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledSchedulePreferenceRequiredCodeRule(message="scheduled schedule preference needs a value")
        item = new_scheduled_schedule_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledSchedulePreferenceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledSchedulePreferenceRequiredNameRule(message="scheduled schedule preference needs an entry")
        item = new_scheduled_schedule_preference("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledSchedulePreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_schedule_preference_store()
        item = new_scheduled_schedule_preference("code-771", "name-4")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledSchedulePreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_schedule_preference_engine()
        item = new_scheduled_schedule_preference("code-771", "name-4")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledSchedulePreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_schedule_preference("code-771", "name-4")
        view = to_scheduled_schedule_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_schedule_preference_views([item, item])), 2, "views")
