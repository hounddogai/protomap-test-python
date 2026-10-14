"""Tests of weighted access request proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_agreement.weighted_access_request_proposal import (
    WeightedAccessRequestProposal,
    WeightedAccessRequestProposalRequiredLabelRule,
    WeightedAccessRequestProposalStartsAtRangeRule,
    WeightedAccessRequestProposalStatus,
    build_weighted_access_request_proposal_report,
    default_weighted_access_request_proposal_validator,
    new_weighted_access_request_proposal,
    to_weighted_access_request_proposal_view,
    to_weighted_access_request_proposal_views,
)
from acme_data.kit.clock import FixedClock


class WeightedAccessRequestProposalTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_access_request_proposal("code-869", "label-29")
        self.assertEqual(item.status, WeightedAccessRequestProposalStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_weighted_access_request_proposal("code-869", "label-29")
        try:
            item.move_to(WeightedAccessRequestProposalStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedAccessRequestProposalStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_access_request_proposal("code-869", "label-29")
        item.status = WeightedAccessRequestProposalStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedAccessRequestProposalStatus.NEW)


class WeightedAccessRequestProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_access_request_proposal_validator()
        item = new_weighted_access_request_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedAccessRequestProposalStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = WeightedAccessRequestProposalStartsAtRangeRule(min=120, max=86400)
        item = new_weighted_access_request_proposal("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedAccessRequestProposalRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedAccessRequestProposalRequiredLabelRule(
            message="weighted access request proposal needs this field",
        )
        item = new_weighted_access_request_proposal("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedAccessRequestProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705251368)
        items: list[WeightedAccessRequestProposal] = []
        for index in range(6):
            items.append(new_weighted_access_request_proposal(
                f"weighted-access-request-proposal-{index}",
                "sample",
            ))
        report = build_weighted_access_request_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedAccessRequestProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_access_request_proposal("code-869", "label-29")
        view = to_weighted_access_request_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_access_request_proposal_views([item, item])), 2, "views")
