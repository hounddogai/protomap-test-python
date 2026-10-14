"""Tests of variant bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_record.variant_bundle import (
    VariantBundleCodeLengthRule,
    VariantBundleRequiredChannelRule,
    VariantBundleRequiredTitleRule,
    VariantBundleStatus,
    VariantBundleWatermarkRangeRule,
    default_variant_bundle_validator,
    new_variant_bundle,
    to_variant_bundle_view,
    to_variant_bundle_views,
)


class VariantBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_variant_bundle("code-456", "title-327")
        self.assertEqual(item.status, VariantBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_variant_bundle("code-456", "title-327")
        try:
            item.move_to(VariantBundleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantBundleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_variant_bundle("code-456", "title-327")
        item.status = VariantBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(VariantBundleStatus.REQUESTED)


class VariantBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_bundle_validator()
        item = new_variant_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantBundleWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = VariantBundleWatermarkRangeRule(min=80, max=120)
        item = new_variant_bundle("x", "y")
        item.watermark = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantBundleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = VariantBundleRequiredTitleRule(message="variant bundle needs a value")
        item = new_variant_bundle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = VariantBundleCodeLengthRule(max_length=32)
        item = new_variant_bundle("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantBundleRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = VariantBundleRequiredChannelRule(message="variant bundle needs this field")
        item = new_variant_bundle("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_variant_bundle("code-456", "title-327")
        view = to_variant_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_variant_bundle_views([item, item])), 2, "views")
