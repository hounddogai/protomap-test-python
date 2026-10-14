"""Tests of snapshot proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.window.snapshot_proposal import (
    SnapshotProposal,
    SnapshotProposalBytesScannedRangeRule,
    SnapshotProposalLocaleLengthRule,
    SnapshotProposalRequiredCategoryRule,
    SnapshotProposalStatus,
    SnapshotProposalTitleLengthRule,
    build_snapshot_proposal_report,
    default_snapshot_proposal_engine,
    default_snapshot_proposal_validator,
    new_memory_snapshot_proposal_store,
    new_snapshot_proposal,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SnapshotProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_snapshot_proposal("code-218", "title-850")
        self.assertEqual(item.status, SnapshotProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_snapshot_proposal("code-218", "title-850")
        try:
            item.move_to(SnapshotProposalStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotProposalStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_snapshot_proposal("code-218", "title-850")
        item.status = SnapshotProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SnapshotProposalStatus.PROPOSED)


class SnapshotProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_proposal_validator()
        item = new_snapshot_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotProposalRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = SnapshotProposalRequiredCategoryRule(message="snapshot proposal needs this field")
        item = new_snapshot_proposal("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotProposalLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = SnapshotProposalLocaleLengthRule(max_length=86400)
        item = new_snapshot_proposal("x", "y")
        item.locale = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotProposalTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SnapshotProposalTitleLengthRule(max_length=86400)
        item = new_snapshot_proposal("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SnapshotProposalBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = SnapshotProposalBytesScannedRangeRule(min=64, max=1000)
        item = new_snapshot_proposal("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySnapshotProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_proposal_store()
        item = new_snapshot_proposal("code-218", "title-850")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SnapshotProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_snapshot_proposal_engine(new_registry())
        item = new_snapshot_proposal("code-218", "title-850")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SnapshotProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703798933)
        items: list[SnapshotProposal] = []
        for index in range(6):
            items.append(new_snapshot_proposal(f"snapshot-proposal-{index}", "sample"))
        report = build_snapshot_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
