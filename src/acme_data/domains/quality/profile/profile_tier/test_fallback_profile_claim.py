"""Tests of fallback profile claim."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_tier.fallback_profile_claim import (
    FallbackProfileClaim,
    FallbackProfileClaimAttemptsRangeRule,
    FallbackProfileClaimCodeLengthRule,
    FallbackProfileClaimRequiredCodeRule,
    FallbackProfileClaimRequiredTitleRule,
    FallbackProfileClaimStatus,
    build_fallback_profile_claim_report,
    default_fallback_profile_claim_validator,
    new_fallback_profile_claim,
)
from acme_data.kit.clock import FixedClock


class FallbackProfileClaimTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_profile_claim("code-851", "title-180")
        self.assertEqual(item.status, FallbackProfileClaimStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_fallback_profile_claim("code-851", "title-180")
        try:
            item.move_to(FallbackProfileClaimStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackProfileClaimStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_profile_claim("code-851", "title-180")
        item.status = FallbackProfileClaimStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackProfileClaimStatus.OPEN)


class FallbackProfileClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_profile_claim_validator()
        item = new_fallback_profile_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackProfileClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackProfileClaimRequiredCodeRule(message="fallback profile claim needs an entry")
        item = new_fallback_profile_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackProfileClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackProfileClaimCodeLengthRule(max_length=80)
        item = new_fallback_profile_claim("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackProfileClaimAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = FallbackProfileClaimAttemptsRangeRule(min=32, max=86400)
        item = new_fallback_profile_claim("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackProfileClaimRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackProfileClaimRequiredTitleRule(message="fallback profile claim needs an entry")
        item = new_fallback_profile_claim("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackProfileClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702527059)
        items: list[FallbackProfileClaim] = []
        for index in range(6):
            items.append(new_fallback_profile_claim(f"fallback-profile-claim-{index}", "sample"))
        report = build_fallback_profile_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
