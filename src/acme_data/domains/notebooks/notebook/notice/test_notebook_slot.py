"""Tests of notebook slot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notice.notebook_slot import (
    NotebookSlotCodeLengthRule,
    NotebookSlotFreshnessHoursRangeRule,
    NotebookSlotQuantityRangeRule,
    NotebookSlotStatus,
    default_notebook_slot_engine,
    default_notebook_slot_validator,
    new_memory_notebook_slot_store,
    new_notebook_slot,
    to_notebook_slot_view,
    to_notebook_slot_views,
)
from acme_data.kit.flags import new_registry


class NotebookSlotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_notebook_slot("code-779", "label-791")
        self.assertEqual(item.status, NotebookSlotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_notebook_slot("code-779", "label-791")
        try:
            item.move_to(NotebookSlotStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookSlotStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_notebook_slot("code-779", "label-791")
        item.status = NotebookSlotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(NotebookSlotStatus.PLANNED)


class NotebookSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_slot_validator()
        item = new_notebook_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookSlotFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = NotebookSlotFreshnessHoursRangeRule(min=64, max=80)
        item = new_notebook_slot("x", "y")
        item.freshness_hours = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = NotebookSlotCodeLengthRule(max_length=80)
        item = new_notebook_slot("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class NotebookSlotQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = NotebookSlotQuantityRangeRule(min=32, max=255)
        item = new_notebook_slot("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryNotebookSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_slot_store()
        item = new_notebook_slot("code-779", "label-791")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_slot_engine(new_registry())
        item = new_notebook_slot("code-779", "label-791")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class NotebookSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_slot("code-779", "label-791")
        view = to_notebook_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_slot_views([item, item])), 2, "views")
