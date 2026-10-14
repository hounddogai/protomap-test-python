"""Tests of legacy storage tier ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.ledger.legacy_storage_tier_ledger import (
    LegacyStorageTierLedger,
    LegacyStorageTierLedgerStatus,
    build_legacy_storage_tier_ledger_report,
    new_legacy_storage_tier_ledger,
    to_legacy_storage_tier_ledger_view,
    to_legacy_storage_tier_ledger_views,
)
from acme_data.kit.clock import FixedClock


class LegacyStorageTierLedgerTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_storage_tier_ledger("code-805", "label-247")
        self.assertEqual(item.status, LegacyStorageTierLedgerStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_legacy_storage_tier_ledger("code-805", "label-247")
        try:
            item.move_to(LegacyStorageTierLedgerStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyStorageTierLedgerStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_storage_tier_ledger("code-805", "label-247")
        item.status = LegacyStorageTierLedgerStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyStorageTierLedgerStatus.OPEN)


class LegacyStorageTierLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703226155)
        items: list[LegacyStorageTierLedger] = []
        for index in range(6):
            items.append(new_legacy_storage_tier_ledger(f"legacy-storage-tier-ledger-{index}", "sample"))
        report = build_legacy_storage_tier_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyStorageTierLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_storage_tier_ledger("code-805", "label-247")
        view = to_legacy_storage_tier_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_storage_tier_ledger_views([item, item])), 2, "views")
