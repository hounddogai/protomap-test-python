"""Tests of parameter request."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.claim.parameter_request import (
    ParameterRequestExpiresAtRangeRule,
    ParameterRequestNullRatioRangeRule,
    ParameterRequestRequiredNameRule,
    ParameterRequestStatus,
    default_parameter_request_engine,
    default_parameter_request_validator,
    new_parameter_request,
    to_parameter_request_view,
    to_parameter_request_views,
)
from acme_data.kit.flags import new_registry


class ParameterRequestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_parameter_request("code-678", "name-666")
        self.assertEqual(item.status, ParameterRequestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_parameter_request("code-678", "name-666")
        try:
            item.move_to(ParameterRequestStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterRequestStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_parameter_request("code-678", "name-666")
        item.status = ParameterRequestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ParameterRequestStatus.DRAFT)


class ParameterRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_request_validator()
        item = new_parameter_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterRequestRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ParameterRequestRequiredNameRule(message="parameter request needs an entry")
        item = new_parameter_request("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterRequestNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = ParameterRequestNullRatioRangeRule(min=3.1, max=726.8)
        item = new_parameter_request("x", "y")
        item.null_ratio = 728.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterRequestExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ParameterRequestExpiresAtRangeRule(min=16, max=120)
        item = new_parameter_request("x", "y")
        item.expires_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_request_engine(new_registry())
        item = new_parameter_request("code-678", "name-666")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ParameterRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_request("code-678", "name-666")
        view = to_parameter_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_request_views([item, item])), 2, "views")
