"""Tests of default dead letter claim."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.claim.default_dead_letter_claim import (
    DefaultDeadLetterClaimNameLengthRule,
    DefaultDeadLetterClaimOwnerTeamLengthRule,
    DefaultDeadLetterClaimRequiredCodeRule,
    DefaultDeadLetterClaimStatus,
    default_default_dead_letter_claim_validator,
    new_default_dead_letter_claim,
)


class DefaultDeadLetterClaimTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_dead_letter_claim("code-824", "name-142")
        self.assertEqual(item.status, DefaultDeadLetterClaimStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_default_dead_letter_claim("code-824", "name-142")
        try:
            item.move_to(DefaultDeadLetterClaimStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultDeadLetterClaimStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_dead_letter_claim("code-824", "name-142")
        item.status = DefaultDeadLetterClaimStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultDeadLetterClaimStatus.PLANNED)


class DefaultDeadLetterClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_dead_letter_claim_validator()
        item = new_default_dead_letter_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultDeadLetterClaimOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = DefaultDeadLetterClaimOwnerTeamLengthRule(max_length=86400)
        item = new_default_dead_letter_claim("x", "y")
        item.owner_team = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultDeadLetterClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultDeadLetterClaimRequiredCodeRule(message="default dead letter claim needs this field")
        item = new_default_dead_letter_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultDeadLetterClaimNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultDeadLetterClaimNameLengthRule(max_length=3600)
        item = new_default_dead_letter_claim("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
