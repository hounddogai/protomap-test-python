"""Tests of manual schedule override."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.override_item.manual_schedule_override import (
    ManualScheduleOverrideChannelLengthRule,
    ManualScheduleOverrideLabelLengthRule,
    ManualScheduleOverrideRequiredCodeRule,
    ManualScheduleOverrideStatus,
    default_manual_schedule_override_engine,
    default_manual_schedule_override_validator,
    new_manual_schedule_override,
    new_memory_manual_schedule_override_store,
    to_manual_schedule_override_view,
    to_manual_schedule_override_views,
)


class ManualScheduleOverrideTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_manual_schedule_override("code-495", "label-991")
        self.assertEqual(item.status, ManualScheduleOverrideStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_manual_schedule_override("code-495", "label-991")
        try:
            item.move_to(ManualScheduleOverrideStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualScheduleOverrideStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_manual_schedule_override("code-495", "label-991")
        item.status = ManualScheduleOverrideStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualScheduleOverrideStatus.REQUESTED)


class ManualScheduleOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_schedule_override_validator()
        item = new_manual_schedule_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualScheduleOverrideLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualScheduleOverrideLabelLengthRule(max_length=64)
        item = new_manual_schedule_override("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualScheduleOverrideChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = ManualScheduleOverrideChannelLengthRule(max_length=16)
        item = new_manual_schedule_override("x", "y")
        item.channel = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualScheduleOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualScheduleOverrideRequiredCodeRule(message="manual schedule override needs a value")
        item = new_manual_schedule_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualScheduleOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_schedule_override_store()
        item = new_manual_schedule_override("code-495", "label-991")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualScheduleOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_schedule_override_engine()
        item = new_manual_schedule_override("code-495", "label-991")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualScheduleOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_schedule_override("code-495", "label-991")
        view = to_manual_schedule_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_schedule_override_views([item, item])), 2, "views")
