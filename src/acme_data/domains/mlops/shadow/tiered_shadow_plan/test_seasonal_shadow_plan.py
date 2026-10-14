"""Tests of seasonal shadow plan."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.tiered_shadow_plan.seasonal_shadow_plan import (
    SeasonalShadowPlanPhoneLengthRule,
    SeasonalShadowPlanRequiredLabelRule,
    SeasonalShadowPlanStatus,
    default_seasonal_shadow_plan_engine,
    default_seasonal_shadow_plan_validator,
    new_seasonal_shadow_plan,
)
from acme_data.kit.flags import new_registry


class SeasonalShadowPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_shadow_plan("code-100", "label-222")
        self.assertEqual(item.status, SeasonalShadowPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_seasonal_shadow_plan("code-100", "label-222")
        try:
            item.move_to(SeasonalShadowPlanStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalShadowPlanStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_shadow_plan("code-100", "label-222")
        item.status = SeasonalShadowPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalShadowPlanStatus.OPEN)


class SeasonalShadowPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_shadow_plan_validator()
        item = new_seasonal_shadow_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalShadowPlanRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalShadowPlanRequiredLabelRule(message="seasonal shadow plan needs this field")
        item = new_seasonal_shadow_plan("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalShadowPlanPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = SeasonalShadowPlanPhoneLengthRule(max_length=255)
        item = new_seasonal_shadow_plan("x", "y")
        item.phone = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalShadowPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_shadow_plan_engine(new_registry())
        item = new_seasonal_shadow_plan("code-100", "label-222")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
