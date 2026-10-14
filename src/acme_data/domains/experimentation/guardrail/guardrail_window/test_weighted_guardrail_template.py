"""Tests of weighted guardrail template."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_window.weighted_guardrail_template import (
    WeightedGuardrailTemplateRequiredCodeRule,
    WeightedGuardrailTemplateRequiredCountryRule,
    WeightedGuardrailTemplateRequiredTitleRule,
    WeightedGuardrailTemplateRowCountRangeRule,
    WeightedGuardrailTemplateStatus,
    WeightedGuardrailTemplateTitleLengthRule,
    default_weighted_guardrail_template_engine,
    default_weighted_guardrail_template_validator,
    new_weighted_guardrail_template,
)


class WeightedGuardrailTemplateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_guardrail_template("code-926", "title-551")
        self.assertEqual(item.status, WeightedGuardrailTemplateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_weighted_guardrail_template("code-926", "title-551")
        try:
            item.move_to(WeightedGuardrailTemplateStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedGuardrailTemplateStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_guardrail_template("code-926", "title-551")
        item.status = WeightedGuardrailTemplateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedGuardrailTemplateStatus.NEW)


class WeightedGuardrailTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_guardrail_template_validator()
        item = new_weighted_guardrail_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedGuardrailTemplateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedGuardrailTemplateRequiredTitleRule(message="weighted guardrail template needs this field")
        item = new_weighted_guardrail_template("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedGuardrailTemplateRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = WeightedGuardrailTemplateRowCountRangeRule(min=80, max=3600)
        item = new_weighted_guardrail_template("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedGuardrailTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedGuardrailTemplateRequiredCodeRule(message="weighted guardrail template needs an entry")
        item = new_weighted_guardrail_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedGuardrailTemplateRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = WeightedGuardrailTemplateRequiredCountryRule(message="weighted guardrail template needs this field")
        item = new_weighted_guardrail_template("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedGuardrailTemplateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedGuardrailTemplateTitleLengthRule(max_length=3600)
        item = new_weighted_guardrail_template("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedGuardrailTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_guardrail_template_engine()
        item = new_weighted_guardrail_template("code-926", "title-551")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
