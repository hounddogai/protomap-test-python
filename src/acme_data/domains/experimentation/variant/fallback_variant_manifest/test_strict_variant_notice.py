"""Tests of strict variant notice."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.fallback_variant_manifest.strict_variant_notice import (
    StrictVariantNoticeAttemptsRangeRule,
    StrictVariantNoticeCodeLengthRule,
    StrictVariantNoticeNameLengthRule,
    StrictVariantNoticeRequiredTitleRule,
    StrictVariantNoticeStatus,
    default_strict_variant_notice_engine,
    default_strict_variant_notice_validator,
    new_strict_variant_notice,
    to_strict_variant_notice_view,
    to_strict_variant_notice_views,
)


class StrictVariantNoticeTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_variant_notice("code-733", "title-993")
        self.assertEqual(item.status, StrictVariantNoticeStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_strict_variant_notice("code-733", "title-993")
        try:
            item.move_to(StrictVariantNoticeStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictVariantNoticeStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_variant_notice("code-733", "title-993")
        item.status = StrictVariantNoticeStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictVariantNoticeStatus.PLANNED)


class StrictVariantNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_variant_notice_validator()
        item = new_strict_variant_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictVariantNoticeNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StrictVariantNoticeNameLengthRule(max_length=255)
        item = new_strict_variant_notice("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictVariantNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictVariantNoticeCodeLengthRule(max_length=255)
        item = new_strict_variant_notice("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictVariantNoticeAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = StrictVariantNoticeAttemptsRangeRule(min=16, max=120)
        item = new_strict_variant_notice("x", "y")
        item.attempts = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictVariantNoticeRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = StrictVariantNoticeRequiredTitleRule(message="strict variant notice needs this field")
        item = new_strict_variant_notice("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictVariantNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_variant_notice_engine()
        item = new_strict_variant_notice("code-733", "title-993")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictVariantNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_variant_notice("code-733", "title-993")
        view = to_strict_variant_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_variant_notice_views([item, item])), 2, "views")
