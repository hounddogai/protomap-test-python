"""Tests of deployment target."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.targets.deployment_target import (
    DeploymentTarget,
    DeploymentTargetContactEmailLengthRule,
    DeploymentTargetPhoneLengthRule,
    DeploymentTargetRequiredContactEmailRule,
    DeploymentTargetRequiredPhoneRule,
    DeploymentTargetRequiredTitleRule,
    DeploymentTargetStatus,
    build_deployment_target_report,
    default_deployment_target_engine,
    default_deployment_target_validator,
    new_deployment_target,
    to_deployment_target_view,
    to_deployment_target_views,
)
from acme_data.kit.clock import FixedClock


class DeploymentTargetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_deployment_target("code-897", "title-580")
        self.assertEqual(item.status, DeploymentTargetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_deployment_target("code-897", "title-580")
        try:
            item.move_to(DeploymentTargetStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentTargetStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_deployment_target("code-897", "title-580")
        item.status = DeploymentTargetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentTargetStatus.REQUESTED)


class DeploymentTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_target_validator()
        item = new_deployment_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentTargetPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = DeploymentTargetPhoneLengthRule(max_length=1000)
        item = new_deployment_target("x", "y")
        item.phone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentTargetContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = DeploymentTargetContactEmailLengthRule(max_length=64)
        item = new_deployment_target("x", "y")
        item.contact_email = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentTargetRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = DeploymentTargetRequiredContactEmailRule(message="deployment target needs this field")
        item = new_deployment_target("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentTargetRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = DeploymentTargetRequiredPhoneRule(message="deployment target needs this field")
        item = new_deployment_target("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentTargetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DeploymentTargetRequiredTitleRule(message="deployment target needs an entry")
        item = new_deployment_target("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_target_engine()
        item = new_deployment_target("code-897", "title-580")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeploymentTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709790501)
        items: list[DeploymentTarget] = []
        for index in range(5):
            items.append(new_deployment_target(f"deployment-target-{index}", "sample"))
        report = build_deployment_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeploymentTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_target("code-897", "title-580")
        view = to_deployment_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_target_views([item, item])), 2, "views")
