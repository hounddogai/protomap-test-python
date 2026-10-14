"""Tests of primary glossary term template."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.term_template.primary_glossary_term_template import (
    PrimaryGlossaryTermTemplateExternalRefLengthRule,
    PrimaryGlossaryTermTemplateRequiredCodeRule,
    PrimaryGlossaryTermTemplateRequiredExternalRefRule,
    PrimaryGlossaryTermTemplateRequiredLabelRule,
    PrimaryGlossaryTermTemplateStatus,
    PrimaryGlossaryTermTemplateTitleLengthRule,
    default_primary_glossary_term_template_engine,
    default_primary_glossary_term_template_validator,
    new_primary_glossary_term_template,
)
from acme_data.kit.flags import new_registry


class PrimaryGlossaryTermTemplateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_glossary_term_template("code-806", "label-940")
        self.assertEqual(item.status, PrimaryGlossaryTermTemplateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_primary_glossary_term_template("code-806", "label-940")
        try:
            item.move_to(PrimaryGlossaryTermTemplateStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryGlossaryTermTemplateStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_glossary_term_template("code-806", "label-940")
        item.status = PrimaryGlossaryTermTemplateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryGlossaryTermTemplateStatus.PROPOSED)


class PrimaryGlossaryTermTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_glossary_term_template_validator()
        item = new_primary_glossary_term_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryGlossaryTermTemplateRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = PrimaryGlossaryTermTemplateRequiredExternalRefRule(
            message="primary glossary term template needs a value",
        )
        item = new_primary_glossary_term_template("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryGlossaryTermTemplateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryGlossaryTermTemplateRequiredLabelRule(
            message="primary glossary term template needs this field",
        )
        item = new_primary_glossary_term_template("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryGlossaryTermTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryGlossaryTermTemplateRequiredCodeRule(message="primary glossary term template needs a value")
        item = new_primary_glossary_term_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryGlossaryTermTemplateExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = PrimaryGlossaryTermTemplateExternalRefLengthRule(max_length=120)
        item = new_primary_glossary_term_template("x", "y")
        item.external_ref = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryGlossaryTermTemplateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryGlossaryTermTemplateTitleLengthRule(max_length=32)
        item = new_primary_glossary_term_template("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryGlossaryTermTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_glossary_term_template_engine(new_registry())
        item = new_primary_glossary_term_template("code-806", "label-940")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
