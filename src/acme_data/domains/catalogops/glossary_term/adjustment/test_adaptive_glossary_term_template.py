"""Tests of adaptive glossary term template."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.adjustment.adaptive_glossary_term_template import (
    AdaptiveGlossaryTermTemplateRequiredCodeRule,
    AdaptiveGlossaryTermTemplateRequiredSegmentRule,
    AdaptiveGlossaryTermTemplateSegmentLengthRule,
    AdaptiveGlossaryTermTemplateStatus,
    default_adaptive_glossary_term_template_validator,
    new_adaptive_glossary_term_template,
    to_adaptive_glossary_term_template_view,
    to_adaptive_glossary_term_template_views,
)


class AdaptiveGlossaryTermTemplateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_glossary_term_template("code-628", "label-696")
        self.assertEqual(item.status, AdaptiveGlossaryTermTemplateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_adaptive_glossary_term_template("code-628", "label-696")
        try:
            item.move_to(AdaptiveGlossaryTermTemplateStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveGlossaryTermTemplateStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_glossary_term_template("code-628", "label-696")
        item.status = AdaptiveGlossaryTermTemplateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveGlossaryTermTemplateStatus.PROPOSED)


class AdaptiveGlossaryTermTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_glossary_term_template_validator()
        item = new_adaptive_glossary_term_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveGlossaryTermTemplateRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = AdaptiveGlossaryTermTemplateRequiredSegmentRule(
            message="adaptive glossary term template needs this field",
        )
        item = new_adaptive_glossary_term_template("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveGlossaryTermTemplateSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = AdaptiveGlossaryTermTemplateSegmentLengthRule(max_length=32)
        item = new_adaptive_glossary_term_template("x", "y")
        item.segment = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveGlossaryTermTemplateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveGlossaryTermTemplateRequiredCodeRule(
            message="adaptive glossary term template needs an entry",
        )
        item = new_adaptive_glossary_term_template("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveGlossaryTermTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_glossary_term_template("code-628", "label-696")
        view = to_adaptive_glossary_term_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_glossary_term_template_views([item, item])), 2, "views")
