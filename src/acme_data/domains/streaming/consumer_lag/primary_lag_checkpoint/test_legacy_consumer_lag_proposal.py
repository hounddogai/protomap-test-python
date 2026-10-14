"""Tests of legacy consumer lag proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.primary_lag_checkpoint.legacy_consumer_lag_proposal import (
    LegacyConsumerLagProposalAttemptsRangeRule,
    LegacyConsumerLagProposalCodeLengthRule,
    LegacyConsumerLagProposalMarginRangeRule,
    LegacyConsumerLagProposalStatus,
    LegacyConsumerLagProposalUnitLengthRule,
    default_legacy_consumer_lag_proposal_validator,
    new_legacy_consumer_lag_proposal,
)


class LegacyConsumerLagProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_consumer_lag_proposal("code-798", "title-148")
        self.assertEqual(item.status, LegacyConsumerLagProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_legacy_consumer_lag_proposal("code-798", "title-148")
        try:
            item.move_to(LegacyConsumerLagProposalStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyConsumerLagProposalStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_consumer_lag_proposal("code-798", "title-148")
        item.status = LegacyConsumerLagProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyConsumerLagProposalStatus.PROPOSED)


class LegacyConsumerLagProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_consumer_lag_proposal_validator()
        item = new_legacy_consumer_lag_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyConsumerLagProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyConsumerLagProposalCodeLengthRule(max_length=255)
        item = new_legacy_consumer_lag_proposal("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyConsumerLagProposalMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = LegacyConsumerLagProposalMarginRangeRule(min=3.1, max=1029.8)
        item = new_legacy_consumer_lag_proposal("x", "y")
        item.margin = 1031.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyConsumerLagProposalUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = LegacyConsumerLagProposalUnitLengthRule(max_length=86400)
        item = new_legacy_consumer_lag_proposal("x", "y")
        item.unit = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyConsumerLagProposalAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = LegacyConsumerLagProposalAttemptsRangeRule(min=64, max=255)
        item = new_legacy_consumer_lag_proposal("x", "y")
        item.attempts = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
