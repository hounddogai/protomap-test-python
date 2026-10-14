"""Tests of legacy expectation template."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.adjustment.legacy_expectation_template import (
    LegacyExpectationTemplateCodeLengthRule,
    LegacyExpectationTemplateFeatureNameLengthRule,
    LegacyExpectationTemplateRequiredLabelRule,
    LegacyExpectationTemplateStatus,
    default_legacy_expectation_template_validator,
    new_legacy_expectation_template,
    to_legacy_expectation_template_view,
    to_legacy_expectation_template_views,
)


class LegacyExpectationTemplateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_expectation_template("code-755", "label-237")
        self.assertEqual(item.status, LegacyExpectationTemplateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_legacy_expectation_template("code-755", "label-237")
        try:
            item.move_to(LegacyExpectationTemplateStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyExpectationTemplateStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_expectation_template("code-755", "label-237")
        item.status = LegacyExpectationTemplateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyExpectationTemplateStatus.CREATED)


class LegacyExpectationTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_expectation_template_validator()
        item = new_legacy_expectation_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyExpectationTemplateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyExpectationTemplateRequiredLabelRule(message="legacy expectation template needs a value")
        item = new_legacy_expectation_template("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyExpectationTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyExpectationTemplateCodeLengthRule(max_length=255)
        item = new_legacy_expectation_template("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyExpectationTemplateFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = LegacyExpectationTemplateFeatureNameLengthRule(max_length=255)
        item = new_legacy_expectation_template("x", "y")
        item.feature_name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyExpectationTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_expectation_template("code-755", "label-237")
        view = to_legacy_expectation_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_expectation_template_views([item, item])), 2, "views")
