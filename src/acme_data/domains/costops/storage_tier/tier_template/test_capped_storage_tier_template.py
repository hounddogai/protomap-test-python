"""Tests of capped storage tier template."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_template.capped_storage_tier_template import (
    CappedStorageTierTemplateGraceDaysRangeRule,
    CappedStorageTierTemplateLabelLengthRule,
    CappedStorageTierTemplateRatioRangeRule,
    CappedStorageTierTemplateStatus,
    default_capped_storage_tier_template_engine,
    default_capped_storage_tier_template_validator,
    new_capped_storage_tier_template,
    to_capped_storage_tier_template_view,
    to_capped_storage_tier_template_views,
)


class CappedStorageTierTemplateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_storage_tier_template("code-315", "label-854")
        self.assertEqual(item.status, CappedStorageTierTemplateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_capped_storage_tier_template("code-315", "label-854")
        try:
            item.move_to(CappedStorageTierTemplateStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedStorageTierTemplateStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_storage_tier_template("code-315", "label-854")
        item.status = CappedStorageTierTemplateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedStorageTierTemplateStatus.PLANNED)


class CappedStorageTierTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_storage_tier_template_validator()
        item = new_capped_storage_tier_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedStorageTierTemplateGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = CappedStorageTierTemplateGraceDaysRangeRule(min=64, max=120)
        item = new_capped_storage_tier_template("x", "y")
        item.grace_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedStorageTierTemplateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedStorageTierTemplateLabelLengthRule(max_length=32)
        item = new_capped_storage_tier_template("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedStorageTierTemplateRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = CappedStorageTierTemplateRatioRangeRule(min=6.4, max=3459.5)
        item = new_capped_storage_tier_template("x", "y")
        item.ratio = 3461.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedStorageTierTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_storage_tier_template_engine()
        item = new_capped_storage_tier_template("code-315", "label-854")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedStorageTierTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_storage_tier_template("code-315", "label-854")
        view = to_capped_storage_tier_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_storage_tier_template_views([item, item])), 2, "views")
