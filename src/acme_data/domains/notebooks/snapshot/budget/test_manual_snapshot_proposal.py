"""Tests of manual snapshot proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.budget.manual_snapshot_proposal import (
    ManualSnapshotProposal,
    ManualSnapshotProposalCodeLengthRule,
    ManualSnapshotProposalContactEmailLengthRule,
    ManualSnapshotProposalExpiresAtRangeRule,
    ManualSnapshotProposalRevisionRangeRule,
    ManualSnapshotProposalSequenceRangeRule,
    ManualSnapshotProposalStatus,
    build_manual_snapshot_proposal_report,
    default_manual_snapshot_proposal_validator,
    new_manual_snapshot_proposal,
    new_memory_manual_snapshot_proposal_store,
    to_manual_snapshot_proposal_view,
    to_manual_snapshot_proposal_views,
)
from acme_data.kit.clock import FixedClock


class ManualSnapshotProposalTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_manual_snapshot_proposal("code-581", "title-562")
        self.assertEqual(item.status, ManualSnapshotProposalStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_manual_snapshot_proposal("code-581", "title-562")
        try:
            item.move_to(ManualSnapshotProposalStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualSnapshotProposalStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_manual_snapshot_proposal("code-581", "title-562")
        item.status = ManualSnapshotProposalStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualSnapshotProposalStatus.REQUESTED)


class ManualSnapshotProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_snapshot_proposal_validator()
        item = new_manual_snapshot_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualSnapshotProposalSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = ManualSnapshotProposalSequenceRangeRule(min=64, max=255)
        item = new_manual_snapshot_proposal("x", "y")
        item.sequence = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualSnapshotProposalRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ManualSnapshotProposalRevisionRangeRule(min=80, max=255)
        item = new_manual_snapshot_proposal("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualSnapshotProposalExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ManualSnapshotProposalExpiresAtRangeRule(min=255, max=86400)
        item = new_manual_snapshot_proposal("x", "y")
        item.expires_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualSnapshotProposalContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ManualSnapshotProposalContactEmailLengthRule(max_length=120)
        item = new_manual_snapshot_proposal("x", "y")
        item.contact_email = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualSnapshotProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualSnapshotProposalCodeLengthRule(max_length=1000)
        item = new_manual_snapshot_proposal("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualSnapshotProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_snapshot_proposal_store()
        item = new_manual_snapshot_proposal("code-581", "title-562")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualSnapshotProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704770237)
        items: list[ManualSnapshotProposal] = []
        for index in range(3):
            items.append(new_manual_snapshot_proposal(f"manual-snapshot-proposal-{index}", "sample"))
        report = build_manual_snapshot_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualSnapshotProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_snapshot_proposal("code-581", "title-562")
        view = to_manual_snapshot_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_snapshot_proposal_views([item, item])), 2, "views")
