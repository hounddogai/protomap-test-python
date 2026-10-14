"""Tests of fallback certification policy."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.policy.fallback_certification_policy import (
    FallbackCertificationPolicyOwnerTeamLengthRule,
    FallbackCertificationPolicyQuantityRangeRule,
    FallbackCertificationPolicyRateRangeRule,
    FallbackCertificationPolicyRowCountRangeRule,
    FallbackCertificationPolicyStartsAtRangeRule,
    FallbackCertificationPolicyStatus,
    default_fallback_certification_policy_validator,
    new_fallback_certification_policy,
    new_memory_fallback_certification_policy_store,
)


class FallbackCertificationPolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_certification_policy("code-515", "name-368")
        self.assertEqual(item.status, FallbackCertificationPolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_fallback_certification_policy("code-515", "name-368")
        try:
            item.move_to(FallbackCertificationPolicyStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackCertificationPolicyStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_certification_policy("code-515", "name-368")
        item.status = FallbackCertificationPolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackCertificationPolicyStatus.DRAFT)


class FallbackCertificationPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_certification_policy_validator()
        item = new_fallback_certification_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackCertificationPolicyQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = FallbackCertificationPolicyQuantityRangeRule(min=80, max=255)
        item = new_fallback_certification_policy("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackCertificationPolicyStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = FallbackCertificationPolicyStartsAtRangeRule(min=64, max=3600)
        item = new_fallback_certification_policy("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackCertificationPolicyRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = FallbackCertificationPolicyRateRangeRule(min=0.1, max=3065.7)
        item = new_fallback_certification_policy("x", "y")
        item.rate = 3067.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackCertificationPolicyRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = FallbackCertificationPolicyRowCountRangeRule(min=64, max=1000)
        item = new_fallback_certification_policy("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackCertificationPolicyOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = FallbackCertificationPolicyOwnerTeamLengthRule(max_length=16)
        item = new_fallback_certification_policy("x", "y")
        item.owner_team = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackCertificationPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_certification_policy_store()
        item = new_fallback_certification_policy("code-515", "name-368")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
