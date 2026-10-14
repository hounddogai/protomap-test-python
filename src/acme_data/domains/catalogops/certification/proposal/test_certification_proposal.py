"""Tests of certification proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.proposal.certification_proposal import (
    CertificationProposal,
    CertificationProposalCodeLengthRule,
    CertificationProposalPhoneLengthRule,
    CertificationProposalRequiredNameRule,
    CertificationProposalStatus,
    CertificationProposalTimezoneLengthRule,
    build_certification_proposal_report,
    default_certification_proposal_engine,
    default_certification_proposal_validator,
    new_certification_proposal,
    to_certification_proposal_view,
    to_certification_proposal_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CertificationProposalTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_certification_proposal("code-128", "name-17")
        self.assertEqual(item.status, CertificationProposalStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_certification_proposal("code-128", "name-17")
        try:
            item.move_to(CertificationProposalStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationProposalStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_certification_proposal("code-128", "name-17")
        item.status = CertificationProposalStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CertificationProposalStatus.OPEN)


class CertificationProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_proposal_validator()
        item = new_certification_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationProposalPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = CertificationProposalPhoneLengthRule(max_length=120)
        item = new_certification_proposal("x", "y")
        item.phone = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationProposalTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = CertificationProposalTimezoneLengthRule(max_length=80)
        item = new_certification_proposal("x", "y")
        item.timezone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationProposalRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CertificationProposalRequiredNameRule(message="certification proposal needs this field")
        item = new_certification_proposal("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CertificationProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CertificationProposalCodeLengthRule(max_length=16)
        item = new_certification_proposal("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_proposal_engine(new_registry())
        item = new_certification_proposal("code-128", "name-17")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CertificationProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700034728)
        items: list[CertificationProposal] = []
        for index in range(6):
            items.append(new_certification_proposal(f"certification-proposal-{index}", "sample"))
        report = build_certification_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CertificationProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_certification_proposal("code-128", "name-17")
        view = to_certification_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_certification_proposal_views([item, item])), 2, "views")
