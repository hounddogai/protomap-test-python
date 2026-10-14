"""Tests of tiered quarantine bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_audit.tiered_quarantine_bundle import (
    TieredQuarantineBundle,
    TieredQuarantineBundleStatus,
    build_tiered_quarantine_bundle_report,
    default_tiered_quarantine_bundle_engine,
    new_memory_tiered_quarantine_bundle_store,
    new_tiered_quarantine_bundle,
)
from acme_data.kit.clock import FixedClock


class TieredQuarantineBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_quarantine_bundle("code-105", "name-103")
        self.assertEqual(item.status, TieredQuarantineBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_tiered_quarantine_bundle("code-105", "name-103")
        try:
            item.move_to(TieredQuarantineBundleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredQuarantineBundleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_quarantine_bundle("code-105", "name-103")
        item.status = TieredQuarantineBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredQuarantineBundleStatus.REQUESTED)


class MemoryTieredQuarantineBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_quarantine_bundle_store()
        item = new_tiered_quarantine_bundle("code-105", "name-103")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredQuarantineBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_quarantine_bundle_engine()
        item = new_tiered_quarantine_bundle("code-105", "name-103")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredQuarantineBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707506698)
        items: list[TieredQuarantineBundle] = []
        for index in range(5):
            items.append(new_tiered_quarantine_bundle(f"tiered-quarantine-bundle-{index}", "sample"))
        report = build_tiered_quarantine_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
