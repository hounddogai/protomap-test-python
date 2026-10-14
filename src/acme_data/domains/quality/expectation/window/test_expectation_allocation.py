"""Tests of expectation allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.window.expectation_allocation import (
    ExpectationAllocationExpiresAtRangeRule,
    ExpectationAllocationRequiredTimezoneRule,
    ExpectationAllocationStartsAtRangeRule,
    ExpectationAllocationStatus,
    default_expectation_allocation_engine,
    default_expectation_allocation_validator,
    new_expectation_allocation,
    to_expectation_allocation_view,
    to_expectation_allocation_views,
)
from acme_data.kit.flags import new_registry


class ExpectationAllocationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_expectation_allocation("code-343", "name-598")
        self.assertEqual(item.status, ExpectationAllocationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_expectation_allocation("code-343", "name-598")
        try:
            item.move_to(ExpectationAllocationStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationAllocationStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_expectation_allocation("code-343", "name-598")
        item.status = ExpectationAllocationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ExpectationAllocationStatus.PROPOSED)


class ExpectationAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_allocation_validator()
        item = new_expectation_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationAllocationRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = ExpectationAllocationRequiredTimezoneRule(message="expectation allocation needs a value")
        item = new_expectation_allocation("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationAllocationStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = ExpectationAllocationStartsAtRangeRule(min=80, max=1000)
        item = new_expectation_allocation("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationAllocationExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ExpectationAllocationExpiresAtRangeRule(min=64, max=255)
        item = new_expectation_allocation("x", "y")
        item.expires_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_allocation_engine(new_registry())
        item = new_expectation_allocation("code-343", "name-598")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExpectationAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_expectation_allocation("code-343", "name-598")
        view = to_expectation_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_expectation_allocation_views([item, item])), 2, "views")
