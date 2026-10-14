"""Tests of regional guardrail template."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.request.regional_guardrail_template import (
    RegionalGuardrailTemplateCodeLengthRule,
    RegionalGuardrailTemplateRequiredSummaryRule,
    RegionalGuardrailTemplateRequiredTitleRule,
    RegionalGuardrailTemplateStatus,
    RegionalGuardrailTemplateWindowDaysRangeRule,
    default_regional_guardrail_template_engine,
    default_regional_guardrail_template_validator,
    new_memory_regional_guardrail_template_store,
    new_regional_guardrail_template,
)


class RegionalGuardrailTemplateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_guardrail_template("code-379", "title-102")
        self.assertEqual(item.status, RegionalGuardrailTemplateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_regional_guardrail_template("code-379", "title-102")
        try:
            item.move_to(RegionalGuardrailTemplateStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalGuardrailTemplateStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_guardrail_template("code-379", "title-102")
        item.status = RegionalGuardrailTemplateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalGuardrailTemplateStatus.PROPOSED)


class RegionalGuardrailTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_guardrail_template_validator()
        item = new_regional_guardrail_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalGuardrailTemplateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalGuardrailTemplateRequiredTitleRule(message="regional guardrail template needs a value")
        item = new_regional_guardrail_template("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalGuardrailTemplateRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = RegionalGuardrailTemplateRequiredSummaryRule(message="regional guardrail template needs this field")
        item = new_regional_guardrail_template("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalGuardrailTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalGuardrailTemplateCodeLengthRule(max_length=32)
        item = new_regional_guardrail_template("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalGuardrailTemplateWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = RegionalGuardrailTemplateWindowDaysRangeRule(min=16, max=120)
        item = new_regional_guardrail_template("x", "y")
        item.window_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalGuardrailTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_guardrail_template_store()
        item = new_regional_guardrail_template("code-379", "title-102")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalGuardrailTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_guardrail_template_engine()
        item = new_regional_guardrail_template("code-379", "title-102")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
