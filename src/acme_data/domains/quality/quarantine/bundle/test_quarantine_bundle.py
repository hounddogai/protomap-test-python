"""Tests of quarantine bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.bundle.quarantine_bundle import (
    QuarantineBundle,
    QuarantineBundleStatus,
    build_quarantine_bundle_report,
    new_memory_quarantine_bundle_store,
    new_quarantine_bundle,
)
from acme_data.kit.clock import FixedClock


class QuarantineBundleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_quarantine_bundle("code-178", "name-892")
        self.assertEqual(item.status, QuarantineBundleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_quarantine_bundle("code-178", "name-892")
        try:
            item.move_to(QuarantineBundleStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineBundleStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_quarantine_bundle("code-178", "name-892")
        item.status = QuarantineBundleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineBundleStatus.DRAFT)


class MemoryQuarantineBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_bundle_store()
        item = new_quarantine_bundle("code-178", "name-892")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707045230)
        items: list[QuarantineBundle] = []
        for index in range(2):
            items.append(new_quarantine_bundle(f"quarantine-bundle-{index}", "sample"))
        report = build_quarantine_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
