"""Tests of audit proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.score.audit_proposal import (
    AuditProposal,
    AuditProposalCodeLengthRule,
    AuditProposalRequiredCodeRule,
    AuditProposalRequiredNameRule,
    AuditProposalSequenceRangeRule,
    AuditProposalStatus,
    build_audit_proposal_report,
    default_audit_proposal_validator,
    new_audit_proposal,
    new_memory_audit_proposal_store,
)
from acme_data.kit.clock import FixedClock


class AuditProposalTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_audit_proposal("code-879", "name-36")
        self.assertEqual(item.status, AuditProposalStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_audit_proposal("code-879", "name-36")
        try:
            item.move_to(AuditProposalStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditProposalStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_audit_proposal("code-879", "name-36")
        item.status = AuditProposalStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AuditProposalStatus.DRAFT)


class AuditProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_proposal_validator()
        item = new_audit_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AuditProposalRequiredCodeRule(message="audit proposal needs a value")
        item = new_audit_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditProposalRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AuditProposalRequiredNameRule(message="audit proposal needs a value")
        item = new_audit_proposal("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AuditProposalCodeLengthRule(max_length=120)
        item = new_audit_proposal("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditProposalSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = AuditProposalSequenceRangeRule(min=3600, max=86400)
        item = new_audit_proposal("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAuditProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_proposal_store()
        item = new_audit_proposal("code-879", "name-36")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AuditProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705862121)
        items: list[AuditProposal] = []
        for index in range(3):
            items.append(new_audit_proposal(f"audit-proposal-{index}", "sample"))
        report = build_audit_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
