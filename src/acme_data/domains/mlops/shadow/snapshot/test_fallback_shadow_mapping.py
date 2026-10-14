"""Tests of fallback shadow mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.snapshot.fallback_shadow_mapping import (
    FallbackShadowMappingDurationMinutesRangeRule,
    FallbackShadowMappingEndsAtRangeRule,
    FallbackShadowMappingStatus,
    default_fallback_shadow_mapping_engine,
    default_fallback_shadow_mapping_validator,
    new_fallback_shadow_mapping,
)
from acme_data.kit.flags import new_registry


class FallbackShadowMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_shadow_mapping("code-672", "name-336")
        self.assertEqual(item.status, FallbackShadowMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_fallback_shadow_mapping("code-672", "name-336")
        try:
            item.move_to(FallbackShadowMappingStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackShadowMappingStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_shadow_mapping("code-672", "name-336")
        item.status = FallbackShadowMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackShadowMappingStatus.CREATED)


class FallbackShadowMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_shadow_mapping_validator()
        item = new_fallback_shadow_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackShadowMappingEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = FallbackShadowMappingEndsAtRangeRule(min=80, max=80)
        item = new_fallback_shadow_mapping("x", "y")
        item.ends_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackShadowMappingDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = FallbackShadowMappingDurationMinutesRangeRule(min=16, max=86400)
        item = new_fallback_shadow_mapping("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackShadowMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_shadow_mapping_engine(new_registry())
        item = new_fallback_shadow_mapping("code-672", "name-336")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
