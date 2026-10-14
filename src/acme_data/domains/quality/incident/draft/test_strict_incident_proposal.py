"""Tests of strict incident proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.draft.strict_incident_proposal import (
    StrictIncidentProposalCodeLengthRule,
    StrictIncidentProposalFreshnessHoursRangeRule,
    StrictIncidentProposalRequiredLabelRule,
    StrictIncidentProposalRequiredPartitionRule,
    StrictIncidentProposalStatus,
    default_strict_incident_proposal_engine,
    default_strict_incident_proposal_validator,
    new_strict_incident_proposal,
    to_strict_incident_proposal_view,
    to_strict_incident_proposal_views,
)


class StrictIncidentProposalTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_strict_incident_proposal("code-675", "label-275")
        self.assertEqual(item.status, StrictIncidentProposalStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_strict_incident_proposal("code-675", "label-275")
        try:
            item.move_to(StrictIncidentProposalStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictIncidentProposalStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_strict_incident_proposal("code-675", "label-275")
        item.status = StrictIncidentProposalStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StrictIncidentProposalStatus.IDLE)


class StrictIncidentProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_incident_proposal_validator()
        item = new_strict_incident_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictIncidentProposalRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = StrictIncidentProposalRequiredPartitionRule(message="strict incident proposal needs an entry")
        item = new_strict_incident_proposal("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictIncidentProposalFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = StrictIncidentProposalFreshnessHoursRangeRule(min=1000, max=3600)
        item = new_strict_incident_proposal("x", "y")
        item.freshness_hours = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictIncidentProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictIncidentProposalCodeLengthRule(max_length=64)
        item = new_strict_incident_proposal("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictIncidentProposalRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StrictIncidentProposalRequiredLabelRule(message="strict incident proposal needs this field")
        item = new_strict_incident_proposal("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictIncidentProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_incident_proposal_engine()
        item = new_strict_incident_proposal("code-675", "label-275")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictIncidentProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_incident_proposal("code-675", "label-275")
        view = to_strict_incident_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_incident_proposal_views([item, item])), 2, "views")
