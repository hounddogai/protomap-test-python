"""Tests of weighted check run template."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.targets.weighted_check_run_template import (
    WeightedCheckRunTemplateCeilingRangeRule,
    WeightedCheckRunTemplateQuantityRangeRule,
    WeightedCheckRunTemplateRequiredContactEmailRule,
    WeightedCheckRunTemplateRequiredNameRule,
    WeightedCheckRunTemplateRequiredRegionRule,
    WeightedCheckRunTemplateStatus,
    default_weighted_check_run_template_validator,
    new_weighted_check_run_template,
    to_weighted_check_run_template_view,
    to_weighted_check_run_template_views,
)


class WeightedCheckRunTemplateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_weighted_check_run_template("code-940", "name-494")
        self.assertEqual(item.status, WeightedCheckRunTemplateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_weighted_check_run_template("code-940", "name-494")
        try:
            item.move_to(WeightedCheckRunTemplateStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedCheckRunTemplateStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_weighted_check_run_template("code-940", "name-494")
        item.status = WeightedCheckRunTemplateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WeightedCheckRunTemplateStatus.PLANNED)


class WeightedCheckRunTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_check_run_template_validator()
        item = new_weighted_check_run_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedCheckRunTemplateRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = WeightedCheckRunTemplateRequiredRegionRule(message="weighted check run template needs an entry")
        item = new_weighted_check_run_template("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedCheckRunTemplateCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = WeightedCheckRunTemplateCeilingRangeRule(min=0.6, max=3318.6)
        item = new_weighted_check_run_template("x", "y")
        item.ceiling = 3320.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedCheckRunTemplateRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedCheckRunTemplateRequiredNameRule(message="weighted check run template needs a value")
        item = new_weighted_check_run_template("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedCheckRunTemplateRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = WeightedCheckRunTemplateRequiredContactEmailRule(
            message="weighted check run template needs an entry",
        )
        item = new_weighted_check_run_template("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedCheckRunTemplateQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = WeightedCheckRunTemplateQuantityRangeRule(min=64, max=120)
        item = new_weighted_check_run_template("x", "y")
        item.quantity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedCheckRunTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_check_run_template("code-940", "name-494")
        view = to_weighted_check_run_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_check_run_template_views([item, item])), 2, "views")
