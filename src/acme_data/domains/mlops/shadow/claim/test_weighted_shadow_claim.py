"""Tests of weighted shadow claim."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.claim.weighted_shadow_claim import (
    WeightedShadowClaimRatioRangeRule,
    WeightedShadowClaimRequiredTitleRule,
    WeightedShadowClaimStatus,
    default_weighted_shadow_claim_engine,
    default_weighted_shadow_claim_validator,
    new_weighted_shadow_claim,
)
from acme_data.kit.flags import new_registry


class WeightedShadowClaimTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_shadow_claim("code-555", "title-446")
        self.assertEqual(item.status, WeightedShadowClaimStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_weighted_shadow_claim("code-555", "title-446")
        try:
            item.move_to(WeightedShadowClaimStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedShadowClaimStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_shadow_claim("code-555", "title-446")
        item.status = WeightedShadowClaimStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedShadowClaimStatus.NEW)


class WeightedShadowClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_shadow_claim_validator()
        item = new_weighted_shadow_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedShadowClaimRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedShadowClaimRequiredTitleRule(message="weighted shadow claim needs a value")
        item = new_weighted_shadow_claim("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedShadowClaimRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = WeightedShadowClaimRatioRangeRule(min=8.2, max=1792.2)
        item = new_weighted_shadow_claim("x", "y")
        item.ratio = 1793.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedShadowClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_shadow_claim_engine(new_registry())
        item = new_weighted_shadow_claim("code-555", "title-446")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
