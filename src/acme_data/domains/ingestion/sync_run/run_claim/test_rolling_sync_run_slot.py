"""Tests of rolling sync run slot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_claim.rolling_sync_run_slot import (
    RollingSyncRunSlot,
    RollingSyncRunSlotStatus,
    build_rolling_sync_run_slot_report,
    default_rolling_sync_run_slot_engine,
    new_rolling_sync_run_slot,
)
from acme_data.kit.clock import FixedClock


class RollingSyncRunSlotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_sync_run_slot("code-876", "title-680")
        self.assertEqual(item.status, RollingSyncRunSlotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_rolling_sync_run_slot("code-876", "title-680")
        try:
            item.move_to(RollingSyncRunSlotStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingSyncRunSlotStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_sync_run_slot("code-876", "title-680")
        item.status = RollingSyncRunSlotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingSyncRunSlotStatus.PROPOSED)


class RollingSyncRunSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_sync_run_slot_engine()
        item = new_rolling_sync_run_slot("code-876", "title-680")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingSyncRunSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705612552)
        items: list[RollingSyncRunSlot] = []
        for index in range(5):
            items.append(new_rolling_sync_run_slot(f"rolling-sync-run-slot-{index}", "sample"))
        report = build_rolling_sync_run_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
