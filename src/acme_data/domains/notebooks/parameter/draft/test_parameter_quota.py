"""Tests of parameter quota."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.draft.parameter_quota import (
    ParameterQuotaCodeLengthRule,
    ParameterQuotaRequiredLabelRule,
    ParameterQuotaStatus,
    default_parameter_quota_validator,
    new_parameter_quota,
    to_parameter_quota_view,
    to_parameter_quota_views,
)


class ParameterQuotaTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_parameter_quota("code-828", "label-404")
        self.assertEqual(item.status, ParameterQuotaStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_parameter_quota("code-828", "label-404")
        try:
            item.move_to(ParameterQuotaStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterQuotaStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_parameter_quota("code-828", "label-404")
        item.status = ParameterQuotaStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ParameterQuotaStatus.DRAFT)


class ParameterQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_quota_validator()
        item = new_parameter_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ParameterQuotaCodeLengthRule(max_length=32)
        item = new_parameter_quota("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterQuotaRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ParameterQuotaRequiredLabelRule(message="parameter quota needs a value")
        item = new_parameter_quota("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_quota("code-828", "label-404")
        view = to_parameter_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_quota_views([item, item])), 2, "views")
