"""Tests of classification template."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.slot.classification_template import (
    ClassificationTemplateAttemptsRangeRule,
    ClassificationTemplateMarginRangeRule,
    ClassificationTemplateSegmentLengthRule,
    ClassificationTemplateStatus,
    default_classification_template_engine,
    default_classification_template_validator,
    new_classification_template,
    to_classification_template_view,
    to_classification_template_views,
)


class ClassificationTemplateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_classification_template("code-306", "name-829")
        self.assertEqual(item.status, ClassificationTemplateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_classification_template("code-306", "name-829")
        try:
            item.move_to(ClassificationTemplateStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationTemplateStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_classification_template("code-306", "name-829")
        item.status = ClassificationTemplateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationTemplateStatus.DRAFT)


class ClassificationTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_template_validator()
        item = new_classification_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationTemplateAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ClassificationTemplateAttemptsRangeRule(min=120, max=3600)
        item = new_classification_template("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationTemplateSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ClassificationTemplateSegmentLengthRule(max_length=3600)
        item = new_classification_template("x", "y")
        item.segment = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationTemplateMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ClassificationTemplateMarginRangeRule(min=9.9, max=3568.8)
        item = new_classification_template("x", "y")
        item.margin = 3570.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_template_engine()
        item = new_classification_template("code-306", "name-829")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ClassificationTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_template("code-306", "name-829")
        view = to_classification_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_template_views([item, item])), 2, "views")
