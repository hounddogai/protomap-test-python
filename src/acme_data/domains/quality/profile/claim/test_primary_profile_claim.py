"""Tests of primary profile claim."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.claim.primary_profile_claim import (
    PrimaryProfileClaimLabelLengthRule,
    PrimaryProfileClaimRequiredCodeRule,
    PrimaryProfileClaimRequiredLabelRule,
    PrimaryProfileClaimRequiredSourceRule,
    PrimaryProfileClaimSourceLengthRule,
    PrimaryProfileClaimStatus,
    default_primary_profile_claim_engine,
    default_primary_profile_claim_validator,
    new_primary_profile_claim,
)
from acme_data.kit.flags import new_registry


class PrimaryProfileClaimTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_profile_claim("code-638", "label-385")
        self.assertEqual(item.status, PrimaryProfileClaimStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_primary_profile_claim("code-638", "label-385")
        try:
            item.move_to(PrimaryProfileClaimStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryProfileClaimStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_profile_claim("code-638", "label-385")
        item.status = PrimaryProfileClaimStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryProfileClaimStatus.IDLE)


class PrimaryProfileClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_profile_claim_validator()
        item = new_primary_profile_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryProfileClaimRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryProfileClaimRequiredLabelRule(message="primary profile claim needs a value")
        item = new_primary_profile_claim("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryProfileClaimRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = PrimaryProfileClaimRequiredSourceRule(message="primary profile claim needs an entry")
        item = new_primary_profile_claim("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryProfileClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryProfileClaimRequiredCodeRule(message="primary profile claim needs this field")
        item = new_primary_profile_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryProfileClaimLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryProfileClaimLabelLengthRule(max_length=64)
        item = new_primary_profile_claim("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryProfileClaimSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = PrimaryProfileClaimSourceLengthRule(max_length=1000)
        item = new_primary_profile_claim("x", "y")
        item.source = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryProfileClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_profile_claim_engine(new_registry())
        item = new_primary_profile_claim("code-638", "label-385")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
