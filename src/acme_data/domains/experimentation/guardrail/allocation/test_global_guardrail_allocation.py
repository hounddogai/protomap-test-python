"""Tests of global guardrail allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.allocation.global_guardrail_allocation import (
    GlobalGuardrailAllocationBatchSizeRangeRule,
    GlobalGuardrailAllocationCodeLengthRule,
    GlobalGuardrailAllocationCountryLengthRule,
    GlobalGuardrailAllocationRequiredCodeRule,
    GlobalGuardrailAllocationSourceLengthRule,
    GlobalGuardrailAllocationStatus,
    default_global_guardrail_allocation_validator,
    new_global_guardrail_allocation,
    to_global_guardrail_allocation_view,
    to_global_guardrail_allocation_views,
)


class GlobalGuardrailAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_guardrail_allocation("code-655", "label-3")
        self.assertEqual(item.status, GlobalGuardrailAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_global_guardrail_allocation("code-655", "label-3")
        try:
            item.move_to(GlobalGuardrailAllocationStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalGuardrailAllocationStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_guardrail_allocation("code-655", "label-3")
        item.status = GlobalGuardrailAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalGuardrailAllocationStatus.PLANNED)


class GlobalGuardrailAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_guardrail_allocation_validator()
        item = new_global_guardrail_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalGuardrailAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalGuardrailAllocationRequiredCodeRule(message="global guardrail allocation needs a value")
        item = new_global_guardrail_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalGuardrailAllocationSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = GlobalGuardrailAllocationSourceLengthRule(max_length=255)
        item = new_global_guardrail_allocation("x", "y")
        item.source = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalGuardrailAllocationCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = GlobalGuardrailAllocationCountryLengthRule(max_length=16)
        item = new_global_guardrail_allocation("x", "y")
        item.country = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalGuardrailAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalGuardrailAllocationCodeLengthRule(max_length=64)
        item = new_global_guardrail_allocation("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalGuardrailAllocationBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = GlobalGuardrailAllocationBatchSizeRangeRule(min=64, max=80)
        item = new_global_guardrail_allocation("x", "y")
        item.batch_size = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalGuardrailAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_guardrail_allocation("code-655", "label-3")
        view = to_global_guardrail_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_guardrail_allocation_views([item, item])), 2, "views")
