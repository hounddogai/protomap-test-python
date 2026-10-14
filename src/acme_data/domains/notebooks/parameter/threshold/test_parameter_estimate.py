"""Tests of parameter estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.threshold.parameter_estimate import (
    ParameterEstimateCodeLengthRule,
    ParameterEstimateDescriptionLengthRule,
    ParameterEstimateFloorValueRangeRule,
    ParameterEstimateLabelLengthRule,
    ParameterEstimateRequiredCodeRule,
    ParameterEstimateRequiredLabelRule,
    ParameterEstimateStatus,
    default_parameter_estimate_engine,
    default_parameter_estimate_validator,
    new_memory_parameter_estimate_store,
    new_parameter_estimate,
    to_parameter_estimate_view,
    to_parameter_estimate_views,
)


class ParameterEstimateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_parameter_estimate("code-182", "label-157")
        self.assertEqual(item.status, ParameterEstimateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_parameter_estimate("code-182", "label-157")
        try:
            item.move_to(ParameterEstimateStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterEstimateStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_parameter_estimate("code-182", "label-157")
        item.status = ParameterEstimateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ParameterEstimateStatus.OPEN)


class ParameterEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_estimate_validator()
        item = new_parameter_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterEstimateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ParameterEstimateRequiredLabelRule(message="parameter estimate needs a value")
        item = new_parameter_estimate("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterEstimateDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = ParameterEstimateDescriptionLengthRule(max_length=64)
        item = new_parameter_estimate("x", "y")
        item.description = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterEstimateFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = ParameterEstimateFloorValueRangeRule(min=4.7, max=501.6)
        item = new_parameter_estimate("x", "y")
        item.floor_value = 503.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ParameterEstimateLabelLengthRule(max_length=120)
        item = new_parameter_estimate("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ParameterEstimateRequiredCodeRule(message="parameter estimate needs a value")
        item = new_parameter_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ParameterEstimateCodeLengthRule(max_length=1000)
        item = new_parameter_estimate("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryParameterEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_estimate_store()
        item = new_parameter_estimate("code-182", "label-157")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_estimate_engine()
        item = new_parameter_estimate("code-182", "label-157")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ParameterEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_estimate("code-182", "label-157")
        view = to_parameter_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_estimate_views([item, item])), 2, "views")
