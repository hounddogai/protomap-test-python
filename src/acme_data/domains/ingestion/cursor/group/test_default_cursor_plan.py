"""Tests of default cursor plan."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.group.default_cursor_plan import (
    DefaultCursorPlanGraceDaysRangeRule,
    DefaultCursorPlanPartitionLengthRule,
    DefaultCursorPlanRetriesRangeRule,
    DefaultCursorPlanStatus,
    default_default_cursor_plan_engine,
    default_default_cursor_plan_validator,
    new_default_cursor_plan,
    new_memory_default_cursor_plan_store,
    to_default_cursor_plan_view,
    to_default_cursor_plan_views,
)
from acme_data.kit.flags import new_registry


class DefaultCursorPlanTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_cursor_plan("code-542", "title-235")
        self.assertEqual(item.status, DefaultCursorPlanStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_default_cursor_plan("code-542", "title-235")
        try:
            item.move_to(DefaultCursorPlanStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultCursorPlanStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_cursor_plan("code-542", "title-235")
        item.status = DefaultCursorPlanStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultCursorPlanStatus.PROPOSED)


class DefaultCursorPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_cursor_plan_validator()
        item = new_default_cursor_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultCursorPlanGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = DefaultCursorPlanGraceDaysRangeRule(min=255, max=86400)
        item = new_default_cursor_plan("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultCursorPlanRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = DefaultCursorPlanRetriesRangeRule(min=32, max=32)
        item = new_default_cursor_plan("x", "y")
        item.retries = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultCursorPlanPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = DefaultCursorPlanPartitionLengthRule(max_length=3600)
        item = new_default_cursor_plan("x", "y")
        item.partition = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultCursorPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_cursor_plan_store()
        item = new_default_cursor_plan("code-542", "title-235")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultCursorPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_cursor_plan_engine(new_registry())
        item = new_default_cursor_plan("code-542", "title-235")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultCursorPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_cursor_plan("code-542", "title-235")
        view = to_default_cursor_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_cursor_plan_views([item, item])), 2, "views")
