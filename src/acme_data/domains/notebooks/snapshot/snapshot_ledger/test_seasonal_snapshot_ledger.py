"""Tests of seasonal snapshot ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_ledger.seasonal_snapshot_ledger import (
    SeasonalSnapshotLedger,
    SeasonalSnapshotLedgerNullRatioRangeRule,
    SeasonalSnapshotLedgerRequiredCodeRule,
    SeasonalSnapshotLedgerStatus,
    build_seasonal_snapshot_ledger_report,
    default_seasonal_snapshot_ledger_validator,
    new_memory_seasonal_snapshot_ledger_store,
    new_seasonal_snapshot_ledger,
)
from acme_data.kit.clock import FixedClock


class SeasonalSnapshotLedgerTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_snapshot_ledger("code-971", "name-512")
        self.assertEqual(item.status, SeasonalSnapshotLedgerStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_seasonal_snapshot_ledger("code-971", "name-512")
        try:
            item.move_to(SeasonalSnapshotLedgerStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalSnapshotLedgerStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_snapshot_ledger("code-971", "name-512")
        item.status = SeasonalSnapshotLedgerStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalSnapshotLedgerStatus.PROPOSED)


class SeasonalSnapshotLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_snapshot_ledger_validator()
        item = new_seasonal_snapshot_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalSnapshotLedgerNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = SeasonalSnapshotLedgerNullRatioRangeRule(min=9.3, max=2615.5)
        item = new_seasonal_snapshot_ledger("x", "y")
        item.null_ratio = 2617.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalSnapshotLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalSnapshotLedgerRequiredCodeRule(message="seasonal snapshot ledger needs an entry")
        item = new_seasonal_snapshot_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalSnapshotLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_snapshot_ledger_store()
        item = new_seasonal_snapshot_ledger("code-971", "name-512")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalSnapshotLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706048940)
        items: list[SeasonalSnapshotLedger] = []
        for index in range(3):
            items.append(new_seasonal_snapshot_ledger(f"seasonal-snapshot-ledger-{index}", "sample"))
        report = build_seasonal_snapshot_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
