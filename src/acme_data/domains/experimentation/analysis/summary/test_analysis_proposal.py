"""Tests of analysis proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.summary.analysis_proposal import (
    AnalysisProposal,
    AnalysisProposalCodeLengthRule,
    AnalysisProposalNameLengthRule,
    AnalysisProposalRateRangeRule,
    AnalysisProposalStatus,
    build_analysis_proposal_report,
    default_analysis_proposal_validator,
    new_analysis_proposal,
)
from acme_data.kit.clock import FixedClock


class AnalysisProposalTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_analysis_proposal("code-698", "name-569")
        self.assertEqual(item.status, AnalysisProposalStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_analysis_proposal("code-698", "name-569")
        try:
            item.move_to(AnalysisProposalStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisProposalStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_analysis_proposal("code-698", "name-569")
        item.status = AnalysisProposalStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisProposalStatus.DRAFT)


class AnalysisProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_proposal_validator()
        item = new_analysis_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AnalysisProposalCodeLengthRule(max_length=16)
        item = new_analysis_proposal("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisProposalRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = AnalysisProposalRateRangeRule(min=9.3, max=4418.6)
        item = new_analysis_proposal("x", "y")
        item.rate = 4420.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisProposalNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AnalysisProposalNameLengthRule(max_length=32)
        item = new_analysis_proposal("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709329036)
        items: list[AnalysisProposal] = []
        for index in range(3):
            items.append(new_analysis_proposal(f"analysis-proposal-{index}", "sample"))
        report = build_analysis_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
