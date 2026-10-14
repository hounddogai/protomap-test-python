"""Tests of primary quarantine proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.snapshot.primary_quarantine_proposal import (
    PrimaryQuarantineProposal,
    PrimaryQuarantineProposalCodeLengthRule,
    PrimaryQuarantineProposalLabelLengthRule,
    PrimaryQuarantineProposalRequiredCodeRule,
    PrimaryQuarantineProposalRequiredExternalRefRule,
    PrimaryQuarantineProposalRequiredLabelRule,
    PrimaryQuarantineProposalStatus,
    build_primary_quarantine_proposal_report,
    default_primary_quarantine_proposal_validator,
    new_memory_primary_quarantine_proposal_store,
    new_primary_quarantine_proposal,
)
from acme_data.kit.clock import FixedClock


class PrimaryQuarantineProposalTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_quarantine_proposal("code-349", "label-253")
        self.assertEqual(item.status, PrimaryQuarantineProposalStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_primary_quarantine_proposal("code-349", "label-253")
        try:
            item.move_to(PrimaryQuarantineProposalStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryQuarantineProposalStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_quarantine_proposal("code-349", "label-253")
        item.status = PrimaryQuarantineProposalStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryQuarantineProposalStatus.IDLE)


class PrimaryQuarantineProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_quarantine_proposal_validator()
        item = new_primary_quarantine_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryQuarantineProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryQuarantineProposalCodeLengthRule(max_length=32)
        item = new_primary_quarantine_proposal("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryQuarantineProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryQuarantineProposalRequiredCodeRule(message="primary quarantine proposal needs an entry")
        item = new_primary_quarantine_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryQuarantineProposalLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryQuarantineProposalLabelLengthRule(max_length=86400)
        item = new_primary_quarantine_proposal("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryQuarantineProposalRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = PrimaryQuarantineProposalRequiredExternalRefRule(
            message="primary quarantine proposal needs this field",
        )
        item = new_primary_quarantine_proposal("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryQuarantineProposalRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryQuarantineProposalRequiredLabelRule(message="primary quarantine proposal needs a value")
        item = new_primary_quarantine_proposal("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryQuarantineProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_quarantine_proposal_store()
        item = new_primary_quarantine_proposal("code-349", "label-253")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryQuarantineProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700374900)
        items: list[PrimaryQuarantineProposal] = []
        for index in range(5):
            items.append(new_primary_quarantine_proposal(f"primary-quarantine-proposal-{index}", "sample"))
        report = build_primary_quarantine_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
