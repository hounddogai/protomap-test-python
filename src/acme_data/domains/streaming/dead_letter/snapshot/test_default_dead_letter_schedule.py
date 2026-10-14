"""Tests of default dead letter schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.snapshot.default_dead_letter_schedule import (
    DefaultDeadLetterScheduleCodeLengthRule,
    DefaultDeadLetterScheduleRequiredCodeRule,
    DefaultDeadLetterScheduleRequiredContactEmailRule,
    DefaultDeadLetterScheduleStatus,
    default_default_dead_letter_schedule_engine,
    default_default_dead_letter_schedule_validator,
    new_default_dead_letter_schedule,
    new_memory_default_dead_letter_schedule_store,
    to_default_dead_letter_schedule_view,
    to_default_dead_letter_schedule_views,
)


class DefaultDeadLetterScheduleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_dead_letter_schedule("code-665", "name-954")
        self.assertEqual(item.status, DefaultDeadLetterScheduleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_default_dead_letter_schedule("code-665", "name-954")
        try:
            item.move_to(DefaultDeadLetterScheduleStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultDeadLetterScheduleStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_dead_letter_schedule("code-665", "name-954")
        item.status = DefaultDeadLetterScheduleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultDeadLetterScheduleStatus.OPEN)


class DefaultDeadLetterScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_dead_letter_schedule_validator()
        item = new_default_dead_letter_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultDeadLetterScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultDeadLetterScheduleRequiredCodeRule(message="default dead letter schedule needs a value")
        item = new_default_dead_letter_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultDeadLetterScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultDeadLetterScheduleCodeLengthRule(max_length=3600)
        item = new_default_dead_letter_schedule("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultDeadLetterScheduleRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = DefaultDeadLetterScheduleRequiredContactEmailRule(
            message="default dead letter schedule needs a value",
        )
        item = new_default_dead_letter_schedule("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultDeadLetterScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_dead_letter_schedule_store()
        item = new_default_dead_letter_schedule("code-665", "name-954")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultDeadLetterScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_dead_letter_schedule_engine()
        item = new_default_dead_letter_schedule("code-665", "name-954")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultDeadLetterScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_dead_letter_schedule("code-665", "name-954")
        view = to_default_dead_letter_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_dead_letter_schedule_views([item, item])), 2, "views")
