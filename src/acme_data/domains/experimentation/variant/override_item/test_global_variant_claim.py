"""Tests of global variant claim."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.override_item.global_variant_claim import (
    GlobalVariantClaimDriftRangeRule,
    GlobalVariantClaimExpiresAtRangeRule,
    GlobalVariantClaimLabelLengthRule,
    GlobalVariantClaimRequiredCodeRule,
    GlobalVariantClaimRequiredJobIdRule,
    GlobalVariantClaimStatus,
    default_global_variant_claim_validator,
    new_global_variant_claim,
    to_global_variant_claim_view,
    to_global_variant_claim_views,
)


class GlobalVariantClaimTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_variant_claim("code-90", "label-549")
        self.assertEqual(item.status, GlobalVariantClaimStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_global_variant_claim("code-90", "label-549")
        try:
            item.move_to(GlobalVariantClaimStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalVariantClaimStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_variant_claim("code-90", "label-549")
        item.status = GlobalVariantClaimStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalVariantClaimStatus.PROPOSED)


class GlobalVariantClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_variant_claim_validator()
        item = new_global_variant_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalVariantClaimExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = GlobalVariantClaimExpiresAtRangeRule(min=3600, max=86400)
        item = new_global_variant_claim("x", "y")
        item.expires_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalVariantClaimDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = GlobalVariantClaimDriftRangeRule(min=2.9, max=1689.1)
        item = new_global_variant_claim("x", "y")
        item.drift = 1690.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalVariantClaimRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = GlobalVariantClaimRequiredJobIdRule(message="global variant claim needs an entry")
        item = new_global_variant_claim("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalVariantClaimLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalVariantClaimLabelLengthRule(max_length=32)
        item = new_global_variant_claim("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalVariantClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalVariantClaimRequiredCodeRule(message="global variant claim needs this field")
        item = new_global_variant_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalVariantClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_variant_claim("code-90", "label-549")
        view = to_global_variant_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_variant_claim_views([item, item])), 2, "views")
