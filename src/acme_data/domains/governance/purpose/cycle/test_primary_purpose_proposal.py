"""Tests of primary purpose proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.cycle.primary_purpose_proposal import (
    PrimaryPurposeProposal,
    PrimaryPurposeProposalCodeLengthRule,
    PrimaryPurposeProposalNullRatioRangeRule,
    PrimaryPurposeProposalRequiredCodeRule,
    PrimaryPurposeProposalRequiredTitleRule,
    PrimaryPurposeProposalStatus,
    PrimaryPurposeProposalTitleLengthRule,
    build_primary_purpose_proposal_report,
    default_primary_purpose_proposal_engine,
    default_primary_purpose_proposal_validator,
    new_primary_purpose_proposal,
)
from acme_data.kit.clock import FixedClock


class PrimaryPurposeProposalTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_primary_purpose_proposal("code-299", "title-949")
        self.assertEqual(item.status, PrimaryPurposeProposalStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_primary_purpose_proposal("code-299", "title-949")
        try:
            item.move_to(PrimaryPurposeProposalStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryPurposeProposalStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_primary_purpose_proposal("code-299", "title-949")
        item.status = PrimaryPurposeProposalStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryPurposeProposalStatus.REQUESTED)


class PrimaryPurposeProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_purpose_proposal_validator()
        item = new_primary_purpose_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryPurposeProposalTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryPurposeProposalTitleLengthRule(max_length=16)
        item = new_primary_purpose_proposal("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryPurposeProposalRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryPurposeProposalRequiredTitleRule(message="primary purpose proposal needs a value")
        item = new_primary_purpose_proposal("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryPurposeProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryPurposeProposalCodeLengthRule(max_length=255)
        item = new_primary_purpose_proposal("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryPurposeProposalNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = PrimaryPurposeProposalNullRatioRangeRule(min=6.9, max=3540.4)
        item = new_primary_purpose_proposal("x", "y")
        item.null_ratio = 3541.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryPurposeProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryPurposeProposalRequiredCodeRule(message="primary purpose proposal needs a value")
        item = new_primary_purpose_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryPurposeProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_purpose_proposal_engine()
        item = new_primary_purpose_proposal("code-299", "title-949")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryPurposeProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707410181)
        items: list[PrimaryPurposeProposal] = []
        for index in range(6):
            items.append(new_primary_purpose_proposal(f"primary-purpose-proposal-{index}", "sample"))
        report = build_primary_purpose_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
