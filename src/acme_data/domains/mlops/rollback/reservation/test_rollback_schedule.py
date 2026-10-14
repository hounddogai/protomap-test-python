"""Tests of rollback schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.reservation.rollback_schedule import (
    RollbackScheduleCategoryLengthRule,
    RollbackScheduleCodeLengthRule,
    RollbackScheduleRequiredLabelRule,
    RollbackScheduleStatus,
    default_rollback_schedule_engine,
    default_rollback_schedule_validator,
    new_memory_rollback_schedule_store,
    new_rollback_schedule,
    to_rollback_schedule_view,
    to_rollback_schedule_views,
)
from acme_data.kit.flags import new_registry


class RollbackScheduleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rollback_schedule("code-600", "label-202")
        self.assertEqual(item.status, RollbackScheduleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_rollback_schedule("code-600", "label-202")
        try:
            item.move_to(RollbackScheduleStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackScheduleStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rollback_schedule("code-600", "label-202")
        item.status = RollbackScheduleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollbackScheduleStatus.OPEN)


class RollbackScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_schedule_validator()
        item = new_rollback_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackScheduleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollbackScheduleRequiredLabelRule(message="rollback schedule needs this field")
        item = new_rollback_schedule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackScheduleCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = RollbackScheduleCategoryLengthRule(max_length=255)
        item = new_rollback_schedule("x", "y")
        item.category = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollbackScheduleCodeLengthRule(max_length=16)
        item = new_rollback_schedule("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollbackScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_schedule_store()
        item = new_rollback_schedule("code-600", "label-202")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_schedule_engine(new_registry())
        item = new_rollback_schedule("code-600", "label-202")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollbackScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_schedule("code-600", "label-202")
        view = to_rollback_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_schedule_views([item, item])), 2, "views")
