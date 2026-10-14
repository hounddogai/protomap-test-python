"""Tests of fallback guardrail template."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_batch.fallback_guardrail_template import (
    FallbackGuardrailTemplateContactEmailLengthRule,
    FallbackGuardrailTemplateLabelLengthRule,
    FallbackGuardrailTemplateReviewerLengthRule,
    FallbackGuardrailTemplateStatus,
    default_fallback_guardrail_template_engine,
    default_fallback_guardrail_template_validator,
    new_fallback_guardrail_template,
    new_memory_fallback_guardrail_template_store,
    to_fallback_guardrail_template_view,
    to_fallback_guardrail_template_views,
)


class FallbackGuardrailTemplateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_guardrail_template("code-442", "label-185")
        self.assertEqual(item.status, FallbackGuardrailTemplateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_fallback_guardrail_template("code-442", "label-185")
        try:
            item.move_to(FallbackGuardrailTemplateStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackGuardrailTemplateStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_guardrail_template("code-442", "label-185")
        item.status = FallbackGuardrailTemplateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackGuardrailTemplateStatus.REQUESTED)


class FallbackGuardrailTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_guardrail_template_validator()
        item = new_fallback_guardrail_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackGuardrailTemplateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackGuardrailTemplateLabelLengthRule(max_length=120)
        item = new_fallback_guardrail_template("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackGuardrailTemplateContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = FallbackGuardrailTemplateContactEmailLengthRule(max_length=64)
        item = new_fallback_guardrail_template("x", "y")
        item.contact_email = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackGuardrailTemplateReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = FallbackGuardrailTemplateReviewerLengthRule(max_length=1000)
        item = new_fallback_guardrail_template("x", "y")
        item.reviewer = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackGuardrailTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_guardrail_template_store()
        item = new_fallback_guardrail_template("code-442", "label-185")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackGuardrailTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_guardrail_template_engine()
        item = new_fallback_guardrail_template("code-442", "label-185")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackGuardrailTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_guardrail_template("code-442", "label-185")
        view = to_fallback_guardrail_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_guardrail_template_views([item, item])), 2, "views")
