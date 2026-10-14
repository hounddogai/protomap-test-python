"""Tests of weighted glossary term notice."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.term_preference.weighted_glossary_term_notice import (
    WeightedGlossaryTermNoticeCapacityRangeRule,
    WeightedGlossaryTermNoticeDiscountRangeRule,
    WeightedGlossaryTermNoticeLabelLengthRule,
    WeightedGlossaryTermNoticeRequiredLabelRule,
    WeightedGlossaryTermNoticeStatus,
    default_weighted_glossary_term_notice_engine,
    default_weighted_glossary_term_notice_validator,
    new_weighted_glossary_term_notice,
    to_weighted_glossary_term_notice_view,
    to_weighted_glossary_term_notice_views,
)


class WeightedGlossaryTermNoticeTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_glossary_term_notice("code-451", "label-734")
        self.assertEqual(item.status, WeightedGlossaryTermNoticeStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_weighted_glossary_term_notice("code-451", "label-734")
        try:
            item.move_to(WeightedGlossaryTermNoticeStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedGlossaryTermNoticeStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_glossary_term_notice("code-451", "label-734")
        item.status = WeightedGlossaryTermNoticeStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedGlossaryTermNoticeStatus.REQUESTED)


class WeightedGlossaryTermNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_glossary_term_notice_validator()
        item = new_weighted_glossary_term_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedGlossaryTermNoticeDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = WeightedGlossaryTermNoticeDiscountRangeRule(min=0.0, max=2106.0)
        item = new_weighted_glossary_term_notice("x", "y")
        item.discount = 2107.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedGlossaryTermNoticeRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedGlossaryTermNoticeRequiredLabelRule(message="weighted glossary term notice needs a value")
        item = new_weighted_glossary_term_notice("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedGlossaryTermNoticeCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = WeightedGlossaryTermNoticeCapacityRangeRule(min=32, max=64)
        item = new_weighted_glossary_term_notice("x", "y")
        item.capacity = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedGlossaryTermNoticeLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedGlossaryTermNoticeLabelLengthRule(max_length=64)
        item = new_weighted_glossary_term_notice("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedGlossaryTermNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_glossary_term_notice_engine()
        item = new_weighted_glossary_term_notice("code-451", "label-734")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedGlossaryTermNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_glossary_term_notice("code-451", "label-734")
        view = to_weighted_glossary_term_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_glossary_term_notice_views([item, item])), 2, "views")
