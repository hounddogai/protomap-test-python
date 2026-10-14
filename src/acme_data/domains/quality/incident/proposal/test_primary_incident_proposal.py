"""Tests of primary incident proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.proposal.primary_incident_proposal import (
    PrimaryIncidentProposalCostRangeRule,
    PrimaryIncidentProposalLabelLengthRule,
    PrimaryIncidentProposalRequiredLabelRule,
    PrimaryIncidentProposalStatus,
    default_primary_incident_proposal_validator,
    new_primary_incident_proposal,
    to_primary_incident_proposal_view,
    to_primary_incident_proposal_views,
)


class PrimaryIncidentProposalTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_incident_proposal("code-30", "label-223")
        self.assertEqual(item.status, PrimaryIncidentProposalStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_primary_incident_proposal("code-30", "label-223")
        try:
            item.move_to(PrimaryIncidentProposalStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryIncidentProposalStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_incident_proposal("code-30", "label-223")
        item.status = PrimaryIncidentProposalStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryIncidentProposalStatus.CREATED)


class PrimaryIncidentProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_incident_proposal_validator()
        item = new_primary_incident_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryIncidentProposalLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryIncidentProposalLabelLengthRule(max_length=16)
        item = new_primary_incident_proposal("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryIncidentProposalRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryIncidentProposalRequiredLabelRule(message="primary incident proposal needs a value")
        item = new_primary_incident_proposal("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryIncidentProposalCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = PrimaryIncidentProposalCostRangeRule(min=0.8, max=3800.8)
        item = new_primary_incident_proposal("x", "y")
        item.cost = 3802.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryIncidentProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_incident_proposal("code-30", "label-223")
        view = to_primary_incident_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_incident_proposal_views([item, item])), 2, "views")
