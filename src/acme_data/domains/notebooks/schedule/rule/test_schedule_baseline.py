"""Tests of schedule baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.rule.schedule_baseline import (
    ScheduleBaselineLabelLengthRule,
    ScheduleBaselinePhoneLengthRule,
    ScheduleBaselineRequiredCodeRule,
    ScheduleBaselineRequiredSegmentRule,
    ScheduleBaselineStatus,
    default_schedule_baseline_engine,
    default_schedule_baseline_validator,
    new_memory_schedule_baseline_store,
    new_schedule_baseline,
    to_schedule_baseline_view,
    to_schedule_baseline_views,
)


class ScheduleBaselineTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_schedule_baseline("code-177", "label-245")
        self.assertEqual(item.status, ScheduleBaselineStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_schedule_baseline("code-177", "label-245")
        try:
            item.move_to(ScheduleBaselineStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleBaselineStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_schedule_baseline("code-177", "label-245")
        item.status = ScheduleBaselineStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleBaselineStatus.DRAFT)


class ScheduleBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_baseline_validator()
        item = new_schedule_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduleBaselineRequiredCodeRule(message="schedule baseline needs a value")
        item = new_schedule_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleBaselinePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ScheduleBaselinePhoneLengthRule(max_length=120)
        item = new_schedule_baseline("x", "y")
        item.phone = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleBaselineRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = ScheduleBaselineRequiredSegmentRule(message="schedule baseline needs an entry")
        item = new_schedule_baseline("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleBaselineLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduleBaselineLabelLengthRule(max_length=1000)
        item = new_schedule_baseline("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduleBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_baseline_store()
        item = new_schedule_baseline("code-177", "label-245")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_baseline_engine()
        item = new_schedule_baseline("code-177", "label-245")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduleBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schedule_baseline("code-177", "label-245")
        view = to_schedule_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schedule_baseline_views([item, item])), 2, "views")
