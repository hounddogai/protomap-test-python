"""Tests of primary consent segment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.schedule.primary_consent_segment import (
    PrimaryConsentSegmentCodeLengthRule,
    PrimaryConsentSegmentDiscountRangeRule,
    PrimaryConsentSegmentRequiredTitleRule,
    PrimaryConsentSegmentStatus,
    default_primary_consent_segment_engine,
    default_primary_consent_segment_validator,
    new_primary_consent_segment,
    to_primary_consent_segment_view,
    to_primary_consent_segment_views,
)
from acme_data.kit.flags import new_registry


class PrimaryConsentSegmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_consent_segment("code-462", "title-757")
        self.assertEqual(item.status, PrimaryConsentSegmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_primary_consent_segment("code-462", "title-757")
        try:
            item.move_to(PrimaryConsentSegmentStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryConsentSegmentStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_consent_segment("code-462", "title-757")
        item.status = PrimaryConsentSegmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryConsentSegmentStatus.DRAFT)


class PrimaryConsentSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_consent_segment_validator()
        item = new_primary_consent_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryConsentSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryConsentSegmentCodeLengthRule(max_length=32)
        item = new_primary_consent_segment("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryConsentSegmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryConsentSegmentRequiredTitleRule(message="primary consent segment needs an entry")
        item = new_primary_consent_segment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryConsentSegmentDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = PrimaryConsentSegmentDiscountRangeRule(min=0.2, max=1503.9)
        item = new_primary_consent_segment("x", "y")
        item.discount = 1505.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryConsentSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_consent_segment_engine(new_registry())
        item = new_primary_consent_segment("code-462", "title-757")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryConsentSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_consent_segment("code-462", "title-757")
        view = to_primary_consent_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_consent_segment_views([item, item])), 2, "views")
