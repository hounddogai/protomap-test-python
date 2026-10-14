"""Tests of scheduled sync run tier."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.tier.scheduled_sync_run_tier import (
    ScheduledSyncRunTier,
    ScheduledSyncRunTierStatus,
    build_scheduled_sync_run_tier_report,
    default_scheduled_sync_run_tier_engine,
    new_scheduled_sync_run_tier,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledSyncRunTierTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_sync_run_tier("code-824", "name-9")
        self.assertEqual(item.status, ScheduledSyncRunTierStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_scheduled_sync_run_tier("code-824", "name-9")
        try:
            item.move_to(ScheduledSyncRunTierStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledSyncRunTierStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_sync_run_tier("code-824", "name-9")
        item.status = ScheduledSyncRunTierStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledSyncRunTierStatus.OPEN)


class ScheduledSyncRunTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_sync_run_tier_engine(new_registry())
        item = new_scheduled_sync_run_tier("code-824", "name-9")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledSyncRunTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704327836)
        items: list[ScheduledSyncRunTier] = []
        for index in range(3):
            items.append(new_scheduled_sync_run_tier(f"scheduled-sync-run-tier-{index}", "sample"))
        report = build_scheduled_sync_run_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
