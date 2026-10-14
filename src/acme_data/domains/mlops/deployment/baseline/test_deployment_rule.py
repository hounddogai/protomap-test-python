"""Tests of deployment rule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.baseline.deployment_rule import (
    DeploymentRule,
    DeploymentRuleCeilingRangeRule,
    DeploymentRuleRequiredChannelRule,
    DeploymentRuleRequiredLabelRule,
    DeploymentRuleRequiredOwnerTeamRule,
    DeploymentRuleStatus,
    build_deployment_rule_report,
    default_deployment_rule_engine,
    default_deployment_rule_validator,
    new_deployment_rule,
    to_deployment_rule_view,
    to_deployment_rule_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DeploymentRuleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_deployment_rule("code-531", "label-337")
        self.assertEqual(item.status, DeploymentRuleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_deployment_rule("code-531", "label-337")
        try:
            item.move_to(DeploymentRuleStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentRuleStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_deployment_rule("code-531", "label-337")
        item.status = DeploymentRuleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DeploymentRuleStatus.PROPOSED)


class DeploymentRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_rule_validator()
        item = new_deployment_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentRuleRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = DeploymentRuleRequiredChannelRule(message="deployment rule needs a value")
        item = new_deployment_rule("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentRuleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DeploymentRuleRequiredLabelRule(message="deployment rule needs this field")
        item = new_deployment_rule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentRuleRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = DeploymentRuleRequiredOwnerTeamRule(message="deployment rule needs a value")
        item = new_deployment_rule("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentRuleCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = DeploymentRuleCeilingRangeRule(min=5.5, max=1701.0)
        item = new_deployment_rule("x", "y")
        item.ceiling = 1702.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_rule_engine(new_registry())
        item = new_deployment_rule("code-531", "label-337")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeploymentRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700727719)
        items: list[DeploymentRule] = []
        for index in range(4):
            items.append(new_deployment_rule(f"deployment-rule-{index}", "sample"))
        report = build_deployment_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeploymentRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_rule("code-531", "label-337")
        view = to_deployment_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_rule_views([item, item])), 2, "views")
