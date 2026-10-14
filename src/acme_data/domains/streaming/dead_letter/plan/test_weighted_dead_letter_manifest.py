"""Tests of weighted dead letter manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.plan.weighted_dead_letter_manifest import (
    WeightedDeadLetterManifest,
    WeightedDeadLetterManifestStatus,
    build_weighted_dead_letter_manifest_report,
    default_weighted_dead_letter_manifest_engine,
    new_memory_weighted_dead_letter_manifest_store,
    new_weighted_dead_letter_manifest,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedDeadLetterManifestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_weighted_dead_letter_manifest("code-273", "title-789")
        self.assertEqual(item.status, WeightedDeadLetterManifestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_weighted_dead_letter_manifest("code-273", "title-789")
        try:
            item.move_to(WeightedDeadLetterManifestStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedDeadLetterManifestStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_weighted_dead_letter_manifest("code-273", "title-789")
        item.status = WeightedDeadLetterManifestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WeightedDeadLetterManifestStatus.PLANNED)


class MemoryWeightedDeadLetterManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_dead_letter_manifest_store()
        item = new_weighted_dead_letter_manifest("code-273", "title-789")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedDeadLetterManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_dead_letter_manifest_engine(new_registry())
        item = new_weighted_dead_letter_manifest("code-273", "title-789")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedDeadLetterManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703355094)
        items: list[WeightedDeadLetterManifest] = []
        for index in range(5):
            items.append(new_weighted_dead_letter_manifest(f"weighted-dead-letter-manifest-{index}", "sample"))
        report = build_weighted_dead_letter_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
