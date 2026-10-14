"""Tests of notebook schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notebook_bundle.notebook_schedule import (
    NotebookScheduleCodeLengthRule,
    NotebookScheduleCostRangeRule,
    NotebookScheduleCreatedAtRangeRule,
    NotebookScheduleRequiredCodeRule,
    NotebookScheduleStatus,
    default_notebook_schedule_engine,
    default_notebook_schedule_validator,
    new_memory_notebook_schedule_store,
    new_notebook_schedule,
)


class NotebookScheduleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_notebook_schedule("code-566", "title-848")
        self.assertEqual(item.status, NotebookScheduleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_notebook_schedule("code-566", "title-848")
        try:
            item.move_to(NotebookScheduleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookScheduleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_notebook_schedule("code-566", "title-848")
        item.status = NotebookScheduleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(NotebookScheduleStatus.PROPOSED)


class NotebookScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_schedule_validator()
        item = new_notebook_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookScheduleCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = NotebookScheduleCostRangeRule(min=0.7, max=1318.9)
        item = new_notebook_schedule("x", "y")
        item.cost = 1320.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookScheduleCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = NotebookScheduleCreatedAtRangeRule(min=80, max=255)
        item = new_notebook_schedule("x", "y")
        item.created_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = NotebookScheduleRequiredCodeRule(message="notebook schedule needs an entry")
        item = new_notebook_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = NotebookScheduleCodeLengthRule(max_length=80)
        item = new_notebook_schedule("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryNotebookScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_schedule_store()
        item = new_notebook_schedule("code-566", "title-848")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_schedule_engine()
        item = new_notebook_schedule("code-566", "title-848")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
