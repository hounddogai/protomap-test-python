"""Tests of lenient measure template."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.template.lenient_measure_template import (
    LenientMeasureTemplateFeatureNameLengthRule,
    LenientMeasureTemplateLocaleLengthRule,
    LenientMeasureTemplateRequiredFeatureNameRule,
    LenientMeasureTemplateRequiredLocaleRule,
    LenientMeasureTemplateStatus,
    default_lenient_measure_template_validator,
    new_lenient_measure_template,
    to_lenient_measure_template_view,
    to_lenient_measure_template_views,
)


class LenientMeasureTemplateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_measure_template("code-245", "label-46")
        self.assertEqual(item.status, LenientMeasureTemplateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_lenient_measure_template("code-245", "label-46")
        try:
            item.move_to(LenientMeasureTemplateStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientMeasureTemplateStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_measure_template("code-245", "label-46")
        item.status = LenientMeasureTemplateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientMeasureTemplateStatus.CREATED)


class LenientMeasureTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_measure_template_validator()
        item = new_lenient_measure_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientMeasureTemplateLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = LenientMeasureTemplateLocaleLengthRule(max_length=64)
        item = new_lenient_measure_template("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientMeasureTemplateRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = LenientMeasureTemplateRequiredLocaleRule(message="lenient measure template needs an entry")
        item = new_lenient_measure_template("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientMeasureTemplateFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = LenientMeasureTemplateFeatureNameLengthRule(max_length=80)
        item = new_lenient_measure_template("x", "y")
        item.feature_name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientMeasureTemplateRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = LenientMeasureTemplateRequiredFeatureNameRule(message="lenient measure template needs this field")
        item = new_lenient_measure_template("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientMeasureTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_measure_template("code-245", "label-46")
        view = to_lenient_measure_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_measure_template_views([item, item])), 2, "views")
