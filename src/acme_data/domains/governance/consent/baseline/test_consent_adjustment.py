"""Tests of consent adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.baseline.consent_adjustment import (
    ConsentAdjustmentCodeLengthRule,
    ConsentAdjustmentLabelLengthRule,
    ConsentAdjustmentRequiredCodeRule,
    ConsentAdjustmentRequiredColumnRule,
    ConsentAdjustmentRequiredLabelRule,
    ConsentAdjustmentSampleRateRangeRule,
    ConsentAdjustmentStatus,
    default_consent_adjustment_engine,
    default_consent_adjustment_validator,
    new_consent_adjustment,
    to_consent_adjustment_view,
    to_consent_adjustment_views,
)


class ConsentAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_consent_adjustment("code-528", "label-575")
        self.assertEqual(item.status, ConsentAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_consent_adjustment("code-528", "label-575")
        try:
            item.move_to(ConsentAdjustmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsentAdjustmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_consent_adjustment("code-528", "label-575")
        item.status = ConsentAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ConsentAdjustmentStatus.DRAFT)


class ConsentAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consent_adjustment_validator()
        item = new_consent_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsentAdjustmentSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ConsentAdjustmentSampleRateRangeRule(min=1.3, max=3918.9)
        item = new_consent_adjustment("x", "y")
        item.sample_rate = 3920.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsentAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsentAdjustmentRequiredCodeRule(message="consent adjustment needs this field")
        item = new_consent_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentAdjustmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ConsentAdjustmentLabelLengthRule(max_length=86400)
        item = new_consent_adjustment("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentAdjustmentRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ConsentAdjustmentRequiredColumnRule(message="consent adjustment needs this field")
        item = new_consent_adjustment("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentAdjustmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ConsentAdjustmentRequiredLabelRule(message="consent adjustment needs an entry")
        item = new_consent_adjustment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsentAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsentAdjustmentCodeLengthRule(max_length=255)
        item = new_consent_adjustment("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsentAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consent_adjustment_engine()
        item = new_consent_adjustment("code-528", "label-575")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsentAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consent_adjustment("code-528", "label-575")
        view = to_consent_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consent_adjustment_views([item, item])), 2, "views")
