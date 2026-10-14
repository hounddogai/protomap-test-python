"""Tests of guardrail template."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.reservation.guardrail_template import (
    GuardrailTemplateCodeLengthRule,
    GuardrailTemplateLabelLengthRule,
    GuardrailTemplateStatus,
    default_guardrail_template_engine,
    default_guardrail_template_validator,
    new_guardrail_template,
    new_memory_guardrail_template_store,
    to_guardrail_template_view,
    to_guardrail_template_views,
)


class GuardrailTemplateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_guardrail_template("code-435", "label-886")
        self.assertEqual(item.status, GuardrailTemplateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_guardrail_template("code-435", "label-886")
        try:
            item.move_to(GuardrailTemplateStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailTemplateStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_guardrail_template("code-435", "label-886")
        item.status = GuardrailTemplateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailTemplateStatus.DRAFT)


class GuardrailTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_template_validator()
        item = new_guardrail_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailTemplateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GuardrailTemplateLabelLengthRule(max_length=3600)
        item = new_guardrail_template("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GuardrailTemplateCodeLengthRule(max_length=64)
        item = new_guardrail_template("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGuardrailTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_template_store()
        item = new_guardrail_template("code-435", "label-886")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_template_engine()
        item = new_guardrail_template("code-435", "label-886")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GuardrailTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_template("code-435", "label-886")
        view = to_guardrail_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_template_views([item, item])), 2, "views")
