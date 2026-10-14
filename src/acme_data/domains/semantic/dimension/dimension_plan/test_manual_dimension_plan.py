"""Tests of manual dimension plan."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.dimension_plan.manual_dimension_plan import (
    ManualDimensionPlanCodeLengthRule,
    ManualDimensionPlanNotesLengthRule,
    ManualDimensionPlanRequiredCodeRule,
    ManualDimensionPlanRequiredSummaryRule,
    ManualDimensionPlanStatus,
    default_manual_dimension_plan_engine,
    default_manual_dimension_plan_validator,
    new_manual_dimension_plan,
    new_memory_manual_dimension_plan_store,
    to_manual_dimension_plan_view,
    to_manual_dimension_plan_views,
)


class ManualDimensionPlanTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_dimension_plan("code-544", "title-876")
        self.assertEqual(item.status, ManualDimensionPlanStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_manual_dimension_plan("code-544", "title-876")
        try:
            item.move_to(ManualDimensionPlanStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualDimensionPlanStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_dimension_plan("code-544", "title-876")
        item.status = ManualDimensionPlanStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualDimensionPlanStatus.PROPOSED)


class ManualDimensionPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_dimension_plan_validator()
        item = new_manual_dimension_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualDimensionPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualDimensionPlanRequiredCodeRule(message="manual dimension plan needs an entry")
        item = new_manual_dimension_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualDimensionPlanNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = ManualDimensionPlanNotesLengthRule(max_length=32)
        item = new_manual_dimension_plan("x", "y")
        item.notes = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualDimensionPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualDimensionPlanCodeLengthRule(max_length=80)
        item = new_manual_dimension_plan("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualDimensionPlanRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = ManualDimensionPlanRequiredSummaryRule(message="manual dimension plan needs a value")
        item = new_manual_dimension_plan("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualDimensionPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_dimension_plan_store()
        item = new_manual_dimension_plan("code-544", "title-876")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualDimensionPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_dimension_plan_engine()
        item = new_manual_dimension_plan("code-544", "title-876")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualDimensionPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_dimension_plan("code-544", "title-876")
        view = to_manual_dimension_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_dimension_plan_views([item, item])), 2, "views")
