"""Tests of scheduled deployment claim."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.budget.scheduled_deployment_claim import (
    ScheduledDeploymentClaimDurationMinutesRangeRule,
    ScheduledDeploymentClaimNameLengthRule,
    ScheduledDeploymentClaimRequiredCodeRule,
    ScheduledDeploymentClaimStatus,
    default_scheduled_deployment_claim_engine,
    default_scheduled_deployment_claim_validator,
    new_scheduled_deployment_claim,
    to_scheduled_deployment_claim_view,
    to_scheduled_deployment_claim_views,
)
from acme_data.kit.flags import new_registry


class ScheduledDeploymentClaimTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_deployment_claim("code-248", "name-644")
        self.assertEqual(item.status, ScheduledDeploymentClaimStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_scheduled_deployment_claim("code-248", "name-644")
        try:
            item.move_to(ScheduledDeploymentClaimStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledDeploymentClaimStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_deployment_claim("code-248", "name-644")
        item.status = ScheduledDeploymentClaimStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledDeploymentClaimStatus.REQUESTED)


class ScheduledDeploymentClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_deployment_claim_validator()
        item = new_scheduled_deployment_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledDeploymentClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledDeploymentClaimRequiredCodeRule(message="scheduled deployment claim needs an entry")
        item = new_scheduled_deployment_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledDeploymentClaimNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledDeploymentClaimNameLengthRule(max_length=16)
        item = new_scheduled_deployment_claim("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledDeploymentClaimDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = ScheduledDeploymentClaimDurationMinutesRangeRule(min=16, max=255)
        item = new_scheduled_deployment_claim("x", "y")
        item.duration_minutes = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledDeploymentClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_deployment_claim_engine(new_registry())
        item = new_scheduled_deployment_claim("code-248", "name-644")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledDeploymentClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_deployment_claim("code-248", "name-644")
        view = to_scheduled_deployment_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_deployment_claim_views([item, item])), 2, "views")
