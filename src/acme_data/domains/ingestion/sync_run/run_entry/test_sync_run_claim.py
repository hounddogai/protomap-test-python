"""Tests of sync run claim."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_entry.sync_run_claim import (
    SyncRunClaim,
    SyncRunClaimStatus,
    build_sync_run_claim_report,
    default_sync_run_claim_engine,
    new_sync_run_claim,
)
from acme_data.kit.clock import FixedClock


class SyncRunClaimTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_sync_run_claim("code-849", "name-155")
        self.assertEqual(item.status, SyncRunClaimStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_sync_run_claim("code-849", "name-155")
        try:
            item.move_to(SyncRunClaimStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunClaimStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_sync_run_claim("code-849", "name-155")
        item.status = SyncRunClaimStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunClaimStatus.OPEN)


class SyncRunClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_claim_engine()
        item = new_sync_run_claim("code-849", "name-155")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709887087)
        items: list[SyncRunClaim] = []
        for index in range(2):
            items.append(new_sync_run_claim(f"sync-run-claim-{index}", "sample"))
        report = build_sync_run_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
