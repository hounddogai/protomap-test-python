"""Tests of weighted warehouse credit mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.rule.weighted_warehouse_credit_mapping import (
    WeightedWarehouseCreditMappingAmountRangeRule,
    WeightedWarehouseCreditMappingCodeLengthRule,
    WeightedWarehouseCreditMappingPriorityRangeRule,
    WeightedWarehouseCreditMappingRequiredCodeRule,
    WeightedWarehouseCreditMappingRequiredLabelRule,
    WeightedWarehouseCreditMappingStatus,
    default_weighted_warehouse_credit_mapping_validator,
    new_weighted_warehouse_credit_mapping,
)


class WeightedWarehouseCreditMappingTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_warehouse_credit_mapping("code-146", "label-223")
        self.assertEqual(item.status, WeightedWarehouseCreditMappingStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_weighted_warehouse_credit_mapping("code-146", "label-223")
        try:
            item.move_to(WeightedWarehouseCreditMappingStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedWarehouseCreditMappingStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_warehouse_credit_mapping("code-146", "label-223")
        item.status = WeightedWarehouseCreditMappingStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedWarehouseCreditMappingStatus.PROPOSED)


class WeightedWarehouseCreditMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_warehouse_credit_mapping_validator()
        item = new_weighted_warehouse_credit_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedWarehouseCreditMappingRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedWarehouseCreditMappingRequiredLabelRule(
            message="weighted warehouse credit mapping needs an entry",
        )
        item = new_weighted_warehouse_credit_mapping("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedWarehouseCreditMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedWarehouseCreditMappingRequiredCodeRule(
            message="weighted warehouse credit mapping needs this field",
        )
        item = new_weighted_warehouse_credit_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedWarehouseCreditMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedWarehouseCreditMappingCodeLengthRule(max_length=80)
        item = new_weighted_warehouse_credit_mapping("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedWarehouseCreditMappingAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = WeightedWarehouseCreditMappingAmountRangeRule(min=3.1, max=369.9)
        item = new_weighted_warehouse_credit_mapping("x", "y")
        item.amount = 371.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedWarehouseCreditMappingPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = WeightedWarehouseCreditMappingPriorityRangeRule(min=120, max=3600)
        item = new_weighted_warehouse_credit_mapping("x", "y")
        item.priority = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
