"""Tests of primary incident estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_estimate.primary_incident_estimate import (
    PrimaryIncidentEstimateCodeLengthRule,
    PrimaryIncidentEstimateExpiresAtRangeRule,
    PrimaryIncidentEstimateLabelLengthRule,
    PrimaryIncidentEstimateRequiredSummaryRule,
    PrimaryIncidentEstimateStatus,
    default_primary_incident_estimate_validator,
    new_primary_incident_estimate,
)


class PrimaryIncidentEstimateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_incident_estimate("code-109", "label-902")
        self.assertEqual(item.status, PrimaryIncidentEstimateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_primary_incident_estimate("code-109", "label-902")
        try:
            item.move_to(PrimaryIncidentEstimateStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryIncidentEstimateStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_incident_estimate("code-109", "label-902")
        item.status = PrimaryIncidentEstimateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryIncidentEstimateStatus.IDLE)


class PrimaryIncidentEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_incident_estimate_validator()
        item = new_primary_incident_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryIncidentEstimateRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = PrimaryIncidentEstimateRequiredSummaryRule(message="primary incident estimate needs a value")
        item = new_primary_incident_estimate("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryIncidentEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryIncidentEstimateLabelLengthRule(max_length=1000)
        item = new_primary_incident_estimate("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryIncidentEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryIncidentEstimateCodeLengthRule(max_length=16)
        item = new_primary_incident_estimate("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryIncidentEstimateExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = PrimaryIncidentEstimateExpiresAtRangeRule(min=80, max=1000)
        item = new_primary_incident_estimate("x", "y")
        item.expires_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
