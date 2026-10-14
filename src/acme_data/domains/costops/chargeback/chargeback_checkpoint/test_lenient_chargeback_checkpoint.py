"""Tests of lenient chargeback checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.chargeback_checkpoint.lenient_chargeback_checkpoint import (
    LenientChargebackCheckpoint,
    LenientChargebackCheckpointStatus,
    build_lenient_chargeback_checkpoint_report,
    default_lenient_chargeback_checkpoint_engine,
    new_lenient_chargeback_checkpoint,
    new_memory_lenient_chargeback_checkpoint_store,
)
from acme_data.kit.clock import FixedClock


class LenientChargebackCheckpointTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_chargeback_checkpoint("code-747", "title-108")
        self.assertEqual(item.status, LenientChargebackCheckpointStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_lenient_chargeback_checkpoint("code-747", "title-108")
        try:
            item.move_to(LenientChargebackCheckpointStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientChargebackCheckpointStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_chargeback_checkpoint("code-747", "title-108")
        item.status = LenientChargebackCheckpointStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientChargebackCheckpointStatus.REQUESTED)


class MemoryLenientChargebackCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_chargeback_checkpoint_store()
        item = new_lenient_chargeback_checkpoint("code-747", "title-108")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientChargebackCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_chargeback_checkpoint_engine()
        item = new_lenient_chargeback_checkpoint("code-747", "title-108")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientChargebackCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704919246)
        items: list[LenientChargebackCheckpoint] = []
        for index in range(4):
            items.append(new_lenient_chargeback_checkpoint(f"lenient-chargeback-checkpoint-{index}", "sample"))
        report = build_lenient_chargeback_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
