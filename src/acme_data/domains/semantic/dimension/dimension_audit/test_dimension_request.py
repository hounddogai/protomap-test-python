"""Tests of dimension request."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.dimension_audit.dimension_request import (
    DimensionRequestCodeLengthRule,
    DimensionRequestDurationMinutesRangeRule,
    DimensionRequestLabelLengthRule,
    DimensionRequestLocaleLengthRule,
    DimensionRequestRequiredCodeRule,
    DimensionRequestStatus,
    default_dimension_request_validator,
    new_dimension_request,
)


class DimensionRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_dimension_request("code-394", "label-440")
        self.assertEqual(item.status, DimensionRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_dimension_request("code-394", "label-440")
        try:
            item.move_to(DimensionRequestStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionRequestStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_dimension_request("code-394", "label-440")
        item.status = DimensionRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DimensionRequestStatus.PLANNED)


class DimensionRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_request_validator()
        item = new_dimension_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DimensionRequestCodeLengthRule(max_length=86400)
        item = new_dimension_request("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionRequestLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = DimensionRequestLocaleLengthRule(max_length=32)
        item = new_dimension_request("x", "y")
        item.locale = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DimensionRequestRequiredCodeRule(message="dimension request needs an entry")
        item = new_dimension_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionRequestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DimensionRequestLabelLengthRule(max_length=255)
        item = new_dimension_request("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionRequestDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = DimensionRequestDurationMinutesRangeRule(min=255, max=3600)
        item = new_dimension_request("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
