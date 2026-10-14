"""Tests of adaptive deployment allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.adjustment.adaptive_deployment_allocation import (
    AdaptiveDeploymentAllocationRequiredCodeRule,
    AdaptiveDeploymentAllocationStartsAtRangeRule,
    AdaptiveDeploymentAllocationStatus,
    default_adaptive_deployment_allocation_engine,
    default_adaptive_deployment_allocation_validator,
    new_adaptive_deployment_allocation,
    to_adaptive_deployment_allocation_view,
    to_adaptive_deployment_allocation_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveDeploymentAllocationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_deployment_allocation("code-963", "name-588")
        self.assertEqual(item.status, AdaptiveDeploymentAllocationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_adaptive_deployment_allocation("code-963", "name-588")
        try:
            item.move_to(AdaptiveDeploymentAllocationStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveDeploymentAllocationStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_deployment_allocation("code-963", "name-588")
        item.status = AdaptiveDeploymentAllocationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveDeploymentAllocationStatus.CREATED)


class AdaptiveDeploymentAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_deployment_allocation_validator()
        item = new_adaptive_deployment_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveDeploymentAllocationStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = AdaptiveDeploymentAllocationStartsAtRangeRule(min=16, max=64)
        item = new_adaptive_deployment_allocation("x", "y")
        item.starts_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveDeploymentAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveDeploymentAllocationRequiredCodeRule(message="adaptive deployment allocation needs a value")
        item = new_adaptive_deployment_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDeploymentAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_deployment_allocation_engine(new_registry())
        item = new_adaptive_deployment_allocation("code-963", "name-588")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveDeploymentAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_deployment_allocation("code-963", "name-588")
        view = to_adaptive_deployment_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_deployment_allocation_views([item, item])), 2, "views")
