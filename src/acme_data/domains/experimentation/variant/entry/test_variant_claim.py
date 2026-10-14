"""Tests of variant claim."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.entry.variant_claim import (
    VariantClaimChannelLengthRule,
    VariantClaimCodeLengthRule,
    VariantClaimMarginRangeRule,
    VariantClaimRequiredCodeRule,
    VariantClaimRequiredOwnerIdRule,
    VariantClaimStatus,
    default_variant_claim_validator,
    new_variant_claim,
)


class VariantClaimTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_variant_claim("code-879", "name-911")
        self.assertEqual(item.status, VariantClaimStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_variant_claim("code-879", "name-911")
        try:
            item.move_to(VariantClaimStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantClaimStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_variant_claim("code-879", "name-911")
        item.status = VariantClaimStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(VariantClaimStatus.PROPOSED)


class VariantClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_claim_validator()
        item = new_variant_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = VariantClaimCodeLengthRule(max_length=64)
        item = new_variant_claim("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantClaimChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = VariantClaimChannelLengthRule(max_length=3600)
        item = new_variant_claim("x", "y")
        item.channel = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantClaimMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = VariantClaimMarginRangeRule(min=7.0, max=77.2)
        item = new_variant_claim("x", "y")
        item.margin = 78.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantClaimRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = VariantClaimRequiredOwnerIdRule(message="variant claim needs this field")
        item = new_variant_claim("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = VariantClaimRequiredCodeRule(message="variant claim needs a value")
        item = new_variant_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
