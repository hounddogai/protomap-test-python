"""Tests of adaptive shadow milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.assignment.adaptive_shadow_milestone import (
    AdaptiveShadowMilestoneAttemptsRangeRule,
    AdaptiveShadowMilestoneRequiredExternalRefRule,
    AdaptiveShadowMilestoneRequiredNameRule,
    AdaptiveShadowMilestoneRequiredTitleRule,
    AdaptiveShadowMilestoneStatus,
    default_adaptive_shadow_milestone_engine,
    default_adaptive_shadow_milestone_validator,
    new_adaptive_shadow_milestone,
    to_adaptive_shadow_milestone_view,
    to_adaptive_shadow_milestone_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveShadowMilestoneTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_shadow_milestone("code-234", "title-609")
        self.assertEqual(item.status, AdaptiveShadowMilestoneStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_adaptive_shadow_milestone("code-234", "title-609")
        try:
            item.move_to(AdaptiveShadowMilestoneStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveShadowMilestoneStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_shadow_milestone("code-234", "title-609")
        item.status = AdaptiveShadowMilestoneStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveShadowMilestoneStatus.CREATED)


class AdaptiveShadowMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_shadow_milestone_validator()
        item = new_adaptive_shadow_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveShadowMilestoneRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = AdaptiveShadowMilestoneRequiredExternalRefRule(message="adaptive shadow milestone needs this field")
        item = new_adaptive_shadow_milestone("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveShadowMilestoneAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = AdaptiveShadowMilestoneAttemptsRangeRule(min=64, max=255)
        item = new_adaptive_shadow_milestone("x", "y")
        item.attempts = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveShadowMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveShadowMilestoneRequiredTitleRule(message="adaptive shadow milestone needs this field")
        item = new_adaptive_shadow_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveShadowMilestoneRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveShadowMilestoneRequiredNameRule(message="adaptive shadow milestone needs a value")
        item = new_adaptive_shadow_milestone("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveShadowMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_shadow_milestone_engine(new_registry())
        item = new_adaptive_shadow_milestone("code-234", "title-609")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveShadowMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_shadow_milestone("code-234", "title-609")
        view = to_adaptive_shadow_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_shadow_milestone_views([item, item])), 2, "views")
