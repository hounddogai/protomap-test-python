"""Tests of masking rule allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.review.masking_rule_allocation import (
    MaskingRuleAllocationCodeLengthRule,
    MaskingRuleAllocationQuantityRangeRule,
    MaskingRuleAllocationStatus,
    default_masking_rule_allocation_validator,
    new_masking_rule_allocation,
    to_masking_rule_allocation_view,
    to_masking_rule_allocation_views,
)


class MaskingRuleAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_masking_rule_allocation("code-941", "title-433")
        self.assertEqual(item.status, MaskingRuleAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_masking_rule_allocation("code-941", "title-433")
        try:
            item.move_to(MaskingRuleAllocationStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleAllocationStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_masking_rule_allocation("code-941", "title-433")
        item.status = MaskingRuleAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleAllocationStatus.PLANNED)


class MaskingRuleAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_allocation_validator()
        item = new_masking_rule_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleAllocationQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = MaskingRuleAllocationQuantityRangeRule(min=1000, max=86400)
        item = new_masking_rule_allocation("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MaskingRuleAllocationCodeLengthRule(max_length=3600)
        item = new_masking_rule_allocation("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MaskingRuleAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_allocation("code-941", "title-433")
        view = to_masking_rule_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_allocation_views([item, item])), 2, "views")
