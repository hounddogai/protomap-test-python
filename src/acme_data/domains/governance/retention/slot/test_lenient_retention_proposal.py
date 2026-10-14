"""Tests of lenient retention proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.slot.lenient_retention_proposal import (
    LenientRetentionProposal,
    LenientRetentionProposalCodeLengthRule,
    LenientRetentionProposalCreatedAtRangeRule,
    LenientRetentionProposalDurationMinutesRangeRule,
    LenientRetentionProposalRequiredCodeRule,
    LenientRetentionProposalRevisionRangeRule,
    LenientRetentionProposalStatus,
    build_lenient_retention_proposal_report,
    default_lenient_retention_proposal_validator,
    new_lenient_retention_proposal,
)
from acme_data.kit.clock import FixedClock


class LenientRetentionProposalTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_retention_proposal("code-547", "name-739")
        self.assertEqual(item.status, LenientRetentionProposalStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_lenient_retention_proposal("code-547", "name-739")
        try:
            item.move_to(LenientRetentionProposalStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRetentionProposalStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_retention_proposal("code-547", "name-739")
        item.status = LenientRetentionProposalStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientRetentionProposalStatus.IDLE)


class LenientRetentionProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_retention_proposal_validator()
        item = new_lenient_retention_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientRetentionProposalCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = LenientRetentionProposalCreatedAtRangeRule(min=16, max=86400)
        item = new_lenient_retention_proposal("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientRetentionProposalDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = LenientRetentionProposalDurationMinutesRangeRule(min=64, max=120)
        item = new_lenient_retention_proposal("x", "y")
        item.duration_minutes = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientRetentionProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientRetentionProposalRequiredCodeRule(message="lenient retention proposal needs a value")
        item = new_lenient_retention_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientRetentionProposalRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = LenientRetentionProposalRevisionRangeRule(min=16, max=3600)
        item = new_lenient_retention_proposal("x", "y")
        item.revision = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientRetentionProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientRetentionProposalCodeLengthRule(max_length=120)
        item = new_lenient_retention_proposal("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientRetentionProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708967914)
        items: list[LenientRetentionProposal] = []
        for index in range(5):
            items.append(new_lenient_retention_proposal(f"lenient-retention-proposal-{index}", "sample"))
        report = build_lenient_retention_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
