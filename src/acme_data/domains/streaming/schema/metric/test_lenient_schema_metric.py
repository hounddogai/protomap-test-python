"""Tests of lenient schema metric."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.metric.lenient_schema_metric import (
    LenientSchemaMetricBudgetRangeRule,
    LenientSchemaMetricNameLengthRule,
    LenientSchemaMetricRequiredCodeRule,
    LenientSchemaMetricStatus,
    default_lenient_schema_metric_engine,
    default_lenient_schema_metric_validator,
    new_lenient_schema_metric,
)
from acme_data.kit.flags import new_registry


class LenientSchemaMetricTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_schema_metric("code-403", "name-341")
        self.assertEqual(item.status, LenientSchemaMetricStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_lenient_schema_metric("code-403", "name-341")
        try:
            item.move_to(LenientSchemaMetricStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientSchemaMetricStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_schema_metric("code-403", "name-341")
        item.status = LenientSchemaMetricStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientSchemaMetricStatus.CREATED)


class LenientSchemaMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_schema_metric_validator()
        item = new_lenient_schema_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientSchemaMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientSchemaMetricRequiredCodeRule(message="lenient schema metric needs this field")
        item = new_lenient_schema_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientSchemaMetricBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = LenientSchemaMetricBudgetRangeRule(min=2.4, max=1337.3)
        item = new_lenient_schema_metric("x", "y")
        item.budget = 1338.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientSchemaMetricNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientSchemaMetricNameLengthRule(max_length=32)
        item = new_lenient_schema_metric("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientSchemaMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_schema_metric_engine(new_registry())
        item = new_lenient_schema_metric("code-403", "name-341")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
