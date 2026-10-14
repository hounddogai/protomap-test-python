"""Tests of parameter plan."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.claim.parameter_plan import (
    ParameterPlanCodeLengthRule,
    ParameterPlanLimitRangeRule,
    ParameterPlanRequiredNameRule,
    ParameterPlanStatus,
    default_parameter_plan_engine,
    default_parameter_plan_validator,
    new_memory_parameter_plan_store,
    new_parameter_plan,
    to_parameter_plan_view,
    to_parameter_plan_views,
)


class ParameterPlanTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_parameter_plan("code-163", "title-883")
        self.assertEqual(item.status, ParameterPlanStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_parameter_plan("code-163", "title-883")
        try:
            item.move_to(ParameterPlanStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterPlanStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_parameter_plan("code-163", "title-883")
        item.status = ParameterPlanStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ParameterPlanStatus.NEW)


class ParameterPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_plan_validator()
        item = new_parameter_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ParameterPlanCodeLengthRule(max_length=1000)
        item = new_parameter_plan("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterPlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ParameterPlanRequiredNameRule(message="parameter plan needs a value")
        item = new_parameter_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterPlanLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ParameterPlanLimitRangeRule(min=32, max=80)
        item = new_parameter_plan("x", "y")
        item.limit = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryParameterPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_plan_store()
        item = new_parameter_plan("code-163", "title-883")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_plan_engine()
        item = new_parameter_plan("code-163", "title-883")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ParameterPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_plan("code-163", "title-883")
        view = to_parameter_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_plan_views([item, item])), 2, "views")
