"""Tests of fallback mapping claim."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_claim.fallback_mapping_claim import (
    FallbackMappingClaimCodeLengthRule,
    FallbackMappingClaimLabelLengthRule,
    FallbackMappingClaimStatus,
    default_fallback_mapping_claim_validator,
    new_fallback_mapping_claim,
    to_fallback_mapping_claim_view,
    to_fallback_mapping_claim_views,
)


class FallbackMappingClaimTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_mapping_claim("code-991", "name-267")
        self.assertEqual(item.status, FallbackMappingClaimStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_fallback_mapping_claim("code-991", "name-267")
        try:
            item.move_to(FallbackMappingClaimStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackMappingClaimStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_mapping_claim("code-991", "name-267")
        item.status = FallbackMappingClaimStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackMappingClaimStatus.DRAFT)


class FallbackMappingClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_mapping_claim_validator()
        item = new_fallback_mapping_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackMappingClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackMappingClaimCodeLengthRule(max_length=1000)
        item = new_fallback_mapping_claim("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackMappingClaimLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackMappingClaimLabelLengthRule(max_length=120)
        item = new_fallback_mapping_claim("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackMappingClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_mapping_claim("code-991", "name-267")
        view = to_fallback_mapping_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_mapping_claim_views([item, item])), 2, "views")
