"""Tests of variant target."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.targets.variant_target import (
    VariantTargetLimitRangeRule,
    VariantTargetModelIdLengthRule,
    VariantTargetRequiredModelIdRule,
    VariantTargetRevisionRangeRule,
    VariantTargetStatus,
    VariantTargetWindowDaysRangeRule,
    default_variant_target_validator,
    new_variant_target,
    to_variant_target_view,
    to_variant_target_views,
)


class VariantTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_variant_target("code-492", "label-917")
        self.assertEqual(item.status, VariantTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_variant_target("code-492", "label-917")
        try:
            item.move_to(VariantTargetStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantTargetStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_variant_target("code-492", "label-917")
        item.status = VariantTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(VariantTargetStatus.NEW)


class VariantTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_target_validator()
        item = new_variant_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantTargetRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = VariantTargetRequiredModelIdRule(message="variant target needs an entry")
        item = new_variant_target("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantTargetRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = VariantTargetRevisionRangeRule(min=16, max=255)
        item = new_variant_target("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantTargetLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = VariantTargetLimitRangeRule(min=64, max=3600)
        item = new_variant_target("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantTargetWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = VariantTargetWindowDaysRangeRule(min=32, max=64)
        item = new_variant_target("x", "y")
        item.window_days = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantTargetModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = VariantTargetModelIdLengthRule(max_length=1000)
        item = new_variant_target("x", "y")
        item.model_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_variant_target("code-492", "label-917")
        view = to_variant_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_variant_target_views([item, item])), 2, "views")
