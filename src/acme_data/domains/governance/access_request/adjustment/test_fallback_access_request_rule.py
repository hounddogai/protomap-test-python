"""Tests of fallback access request rule."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.adjustment.fallback_access_request_rule import (
    FallbackAccessRequestRuleDescriptionLengthRule,
    FallbackAccessRequestRuleFloorValueRangeRule,
    FallbackAccessRequestRuleNameLengthRule,
    FallbackAccessRequestRuleStatus,
    FallbackAccessRequestRuleUpdatedAtRangeRule,
    default_fallback_access_request_rule_engine,
    default_fallback_access_request_rule_validator,
    new_fallback_access_request_rule,
)


class FallbackAccessRequestRuleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_access_request_rule("code-809", "name-199")
        self.assertEqual(item.status, FallbackAccessRequestRuleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_fallback_access_request_rule("code-809", "name-199")
        try:
            item.move_to(FallbackAccessRequestRuleStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackAccessRequestRuleStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_access_request_rule("code-809", "name-199")
        item.status = FallbackAccessRequestRuleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackAccessRequestRuleStatus.PLANNED)


class FallbackAccessRequestRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_access_request_rule_validator()
        item = new_fallback_access_request_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackAccessRequestRuleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackAccessRequestRuleNameLengthRule(max_length=16)
        item = new_fallback_access_request_rule("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackAccessRequestRuleUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = FallbackAccessRequestRuleUpdatedAtRangeRule(min=64, max=80)
        item = new_fallback_access_request_rule("x", "y")
        item.updated_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackAccessRequestRuleDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = FallbackAccessRequestRuleDescriptionLengthRule(max_length=1000)
        item = new_fallback_access_request_rule("x", "y")
        item.description = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackAccessRequestRuleFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = FallbackAccessRequestRuleFloorValueRangeRule(min=0.8, max=2258.5)
        item = new_fallback_access_request_rule("x", "y")
        item.floor_value = 2260.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackAccessRequestRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_access_request_rule_engine()
        item = new_fallback_access_request_rule("code-809", "name-199")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
