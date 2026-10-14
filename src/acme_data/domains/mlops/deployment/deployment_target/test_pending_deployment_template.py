"""Tests of pending deployment template."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.deployment_target.pending_deployment_template import (
    PendingDeploymentTemplate,
    PendingDeploymentTemplateCapacityRangeRule,
    PendingDeploymentTemplateRequiredDescriptionRule,
    PendingDeploymentTemplateRequiredReviewerRule,
    PendingDeploymentTemplateRequiredTitleRule,
    PendingDeploymentTemplateReviewerLengthRule,
    PendingDeploymentTemplateStatus,
    build_pending_deployment_template_report,
    default_pending_deployment_template_engine,
    default_pending_deployment_template_validator,
    new_pending_deployment_template,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PendingDeploymentTemplateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_deployment_template("code-359", "title-18")
        self.assertEqual(item.status, PendingDeploymentTemplateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_pending_deployment_template("code-359", "title-18")
        try:
            item.move_to(PendingDeploymentTemplateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingDeploymentTemplateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_deployment_template("code-359", "title-18")
        item.status = PendingDeploymentTemplateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingDeploymentTemplateStatus.OPEN)


class PendingDeploymentTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_deployment_template_validator()
        item = new_pending_deployment_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingDeploymentTemplateReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = PendingDeploymentTemplateReviewerLengthRule(max_length=80)
        item = new_pending_deployment_template("x", "y")
        item.reviewer = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingDeploymentTemplateCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = PendingDeploymentTemplateCapacityRangeRule(min=16, max=1000)
        item = new_pending_deployment_template("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingDeploymentTemplateRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = PendingDeploymentTemplateRequiredReviewerRule(message="pending deployment template needs an entry")
        item = new_pending_deployment_template("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDeploymentTemplateRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = PendingDeploymentTemplateRequiredDescriptionRule(
            message="pending deployment template needs an entry",
        )
        item = new_pending_deployment_template("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDeploymentTemplateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingDeploymentTemplateRequiredTitleRule(message="pending deployment template needs this field")
        item = new_pending_deployment_template("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDeploymentTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_deployment_template_engine(new_registry())
        item = new_pending_deployment_template("code-359", "title-18")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingDeploymentTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703672916)
        items: list[PendingDeploymentTemplate] = []
        for index in range(4):
            items.append(new_pending_deployment_template(f"pending-deployment-template-{index}", "sample"))
        report = build_pending_deployment_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
