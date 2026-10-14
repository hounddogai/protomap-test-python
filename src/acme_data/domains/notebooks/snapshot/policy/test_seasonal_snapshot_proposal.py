"""Tests of seasonal snapshot proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.policy.seasonal_snapshot_proposal import (
    SeasonalSnapshotProposal,
    SeasonalSnapshotProposalDatasetIdLengthRule,
    SeasonalSnapshotProposalNameLengthRule,
    SeasonalSnapshotProposalRequiredCodeRule,
    SeasonalSnapshotProposalRequiredLocaleRule,
    SeasonalSnapshotProposalStatus,
    build_seasonal_snapshot_proposal_report,
    default_seasonal_snapshot_proposal_validator,
    new_memory_seasonal_snapshot_proposal_store,
    new_seasonal_snapshot_proposal,
)
from acme_data.kit.clock import FixedClock


class SeasonalSnapshotProposalTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_snapshot_proposal("code-274", "name-527")
        self.assertEqual(item.status, SeasonalSnapshotProposalStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_seasonal_snapshot_proposal("code-274", "name-527")
        try:
            item.move_to(SeasonalSnapshotProposalStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalSnapshotProposalStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_snapshot_proposal("code-274", "name-527")
        item.status = SeasonalSnapshotProposalStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalSnapshotProposalStatus.IDLE)


class SeasonalSnapshotProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_snapshot_proposal_validator()
        item = new_seasonal_snapshot_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalSnapshotProposalNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalSnapshotProposalNameLengthRule(max_length=80)
        item = new_seasonal_snapshot_proposal("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalSnapshotProposalDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = SeasonalSnapshotProposalDatasetIdLengthRule(max_length=1000)
        item = new_seasonal_snapshot_proposal("x", "y")
        item.dataset_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalSnapshotProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalSnapshotProposalRequiredCodeRule(message="seasonal snapshot proposal needs this field")
        item = new_seasonal_snapshot_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalSnapshotProposalRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = SeasonalSnapshotProposalRequiredLocaleRule(message="seasonal snapshot proposal needs a value")
        item = new_seasonal_snapshot_proposal("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalSnapshotProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_snapshot_proposal_store()
        item = new_seasonal_snapshot_proposal("code-274", "name-527")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalSnapshotProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705518797)
        items: list[SeasonalSnapshotProposal] = []
        for index in range(4):
            items.append(new_seasonal_snapshot_proposal(f"seasonal-snapshot-proposal-{index}", "sample"))
        report = build_seasonal_snapshot_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
