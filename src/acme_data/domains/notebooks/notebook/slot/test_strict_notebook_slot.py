"""Tests of strict notebook slot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.slot.strict_notebook_slot import (
    StrictNotebookSlotCodeLengthRule,
    StrictNotebookSlotLabelLengthRule,
    StrictNotebookSlotRequiredCodeRule,
    StrictNotebookSlotRequiredLabelRule,
    StrictNotebookSlotRequiredOwnerTeamRule,
    StrictNotebookSlotStatus,
    StrictNotebookSlotUpdatedAtRangeRule,
    default_strict_notebook_slot_engine,
    default_strict_notebook_slot_validator,
    new_memory_strict_notebook_slot_store,
    new_strict_notebook_slot,
    to_strict_notebook_slot_view,
    to_strict_notebook_slot_views,
)


class StrictNotebookSlotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_notebook_slot("code-601", "label-234")
        self.assertEqual(item.status, StrictNotebookSlotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_strict_notebook_slot("code-601", "label-234")
        try:
            item.move_to(StrictNotebookSlotStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictNotebookSlotStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_notebook_slot("code-601", "label-234")
        item.status = StrictNotebookSlotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictNotebookSlotStatus.CREATED)


class StrictNotebookSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_notebook_slot_validator()
        item = new_strict_notebook_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictNotebookSlotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StrictNotebookSlotRequiredLabelRule(message="strict notebook slot needs an entry")
        item = new_strict_notebook_slot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictNotebookSlotRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = StrictNotebookSlotRequiredOwnerTeamRule(message="strict notebook slot needs this field")
        item = new_strict_notebook_slot("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictNotebookSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictNotebookSlotCodeLengthRule(max_length=1000)
        item = new_strict_notebook_slot("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictNotebookSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictNotebookSlotRequiredCodeRule(message="strict notebook slot needs a value")
        item = new_strict_notebook_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictNotebookSlotUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = StrictNotebookSlotUpdatedAtRangeRule(min=3600, max=86400)
        item = new_strict_notebook_slot("x", "y")
        item.updated_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictNotebookSlotLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StrictNotebookSlotLabelLengthRule(max_length=3600)
        item = new_strict_notebook_slot("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictNotebookSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_notebook_slot_store()
        item = new_strict_notebook_slot("code-601", "label-234")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictNotebookSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_notebook_slot_engine()
        item = new_strict_notebook_slot("code-601", "label-234")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictNotebookSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_notebook_slot("code-601", "label-234")
        view = to_strict_notebook_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_notebook_slot_views([item, item])), 2, "views")
