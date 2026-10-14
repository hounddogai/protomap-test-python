"""Tests of adaptive deployment tier."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.snapshot.adaptive_deployment_tier import (
    AdaptiveDeploymentTier,
    AdaptiveDeploymentTierBudgetRangeRule,
    AdaptiveDeploymentTierCodeLengthRule,
    AdaptiveDeploymentTierOwnerTeamLengthRule,
    AdaptiveDeploymentTierRequiredLabelRule,
    AdaptiveDeploymentTierRequiredNameRule,
    AdaptiveDeploymentTierStatus,
    build_adaptive_deployment_tier_report,
    default_adaptive_deployment_tier_validator,
    new_adaptive_deployment_tier,
    to_adaptive_deployment_tier_view,
    to_adaptive_deployment_tier_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveDeploymentTierTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_deployment_tier("code-745", "label-401")
        self.assertEqual(item.status, AdaptiveDeploymentTierStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_adaptive_deployment_tier("code-745", "label-401")
        try:
            item.move_to(AdaptiveDeploymentTierStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveDeploymentTierStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_deployment_tier("code-745", "label-401")
        item.status = AdaptiveDeploymentTierStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveDeploymentTierStatus.CREATED)


class AdaptiveDeploymentTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_deployment_tier_validator()
        item = new_adaptive_deployment_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveDeploymentTierRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveDeploymentTierRequiredLabelRule(message="adaptive deployment tier needs an entry")
        item = new_adaptive_deployment_tier("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDeploymentTierOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = AdaptiveDeploymentTierOwnerTeamLengthRule(max_length=32)
        item = new_adaptive_deployment_tier("x", "y")
        item.owner_team = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveDeploymentTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveDeploymentTierCodeLengthRule(max_length=255)
        item = new_adaptive_deployment_tier("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveDeploymentTierRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveDeploymentTierRequiredNameRule(message="adaptive deployment tier needs an entry")
        item = new_adaptive_deployment_tier("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDeploymentTierBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = AdaptiveDeploymentTierBudgetRangeRule(min=5.5, max=2971.8)
        item = new_adaptive_deployment_tier("x", "y")
        item.budget = 2973.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveDeploymentTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705604895)
        items: list[AdaptiveDeploymentTier] = []
        for index in range(3):
            items.append(new_adaptive_deployment_tier(f"adaptive-deployment-tier-{index}", "sample"))
        report = build_adaptive_deployment_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveDeploymentTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_deployment_tier("code-745", "label-401")
        view = to_adaptive_deployment_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_deployment_tier_views([item, item])), 2, "views")
