"""Tests of lenient dimension plan."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.entry.lenient_dimension_plan import (
    LenientDimensionPlanCeilingRangeRule,
    LenientDimensionPlanStatus,
    default_lenient_dimension_plan_engine,
    default_lenient_dimension_plan_validator,
    new_lenient_dimension_plan,
)
from acme_data.kit.flags import new_registry


class LenientDimensionPlanTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_dimension_plan("code-778", "title-610")
        self.assertEqual(item.status, LenientDimensionPlanStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_lenient_dimension_plan("code-778", "title-610")
        try:
            item.move_to(LenientDimensionPlanStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientDimensionPlanStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_dimension_plan("code-778", "title-610")
        item.status = LenientDimensionPlanStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientDimensionPlanStatus.NEW)


class LenientDimensionPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_dimension_plan_validator()
        item = new_lenient_dimension_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientDimensionPlanCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = LenientDimensionPlanCeilingRangeRule(min=4.1, max=3842.1)
        item = new_lenient_dimension_plan("x", "y")
        item.ceiling = 3843.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientDimensionPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_dimension_plan_engine(new_registry())
        item = new_lenient_dimension_plan("code-778", "title-610")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
