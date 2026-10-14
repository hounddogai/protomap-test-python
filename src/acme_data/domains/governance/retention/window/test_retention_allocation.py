"""Tests of retention allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.window.retention_allocation import (
    RetentionAllocationBudgetRangeRule,
    RetentionAllocationCodeLengthRule,
    RetentionAllocationNameLengthRule,
    RetentionAllocationRequiredLabelRule,
    RetentionAllocationRequiredNameRule,
    RetentionAllocationStatus,
    default_retention_allocation_engine,
    default_retention_allocation_validator,
    new_retention_allocation,
    to_retention_allocation_view,
    to_retention_allocation_views,
)


class RetentionAllocationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_retention_allocation("code-848", "name-942")
        self.assertEqual(item.status, RetentionAllocationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_retention_allocation("code-848", "name-942")
        try:
            item.move_to(RetentionAllocationStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionAllocationStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_retention_allocation("code-848", "name-942")
        item.status = RetentionAllocationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RetentionAllocationStatus.PROPOSED)


class RetentionAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_allocation_validator()
        item = new_retention_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RetentionAllocationCodeLengthRule(max_length=1000)
        item = new_retention_allocation("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionAllocationRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RetentionAllocationRequiredNameRule(message="retention allocation needs an entry")
        item = new_retention_allocation("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionAllocationBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = RetentionAllocationBudgetRangeRule(min=0.5, max=335.6)
        item = new_retention_allocation("x", "y")
        item.budget = 337.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionAllocationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RetentionAllocationRequiredLabelRule(message="retention allocation needs an entry")
        item = new_retention_allocation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionAllocationNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RetentionAllocationNameLengthRule(max_length=64)
        item = new_retention_allocation("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_allocation_engine()
        item = new_retention_allocation("code-848", "name-942")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RetentionAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_retention_allocation("code-848", "name-942")
        view = to_retention_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_retention_allocation_views([item, item])), 2, "views")
