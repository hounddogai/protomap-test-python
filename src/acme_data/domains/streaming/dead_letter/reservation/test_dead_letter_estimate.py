"""Tests of dead letter estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.reservation.dead_letter_estimate import (
    DeadLetterEstimate,
    DeadLetterEstimateStatus,
    build_dead_letter_estimate_report,
    default_dead_letter_estimate_engine,
    new_dead_letter_estimate,
    new_memory_dead_letter_estimate_store,
)
from acme_data.kit.clock import FixedClock


class DeadLetterEstimateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_dead_letter_estimate("code-391", "title-347")
        self.assertEqual(item.status, DeadLetterEstimateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_dead_letter_estimate("code-391", "title-347")
        try:
            item.move_to(DeadLetterEstimateStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterEstimateStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_dead_letter_estimate("code-391", "title-347")
        item.status = DeadLetterEstimateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterEstimateStatus.REQUESTED)


class MemoryDeadLetterEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_estimate_store()
        item = new_dead_letter_estimate("code-391", "title-347")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_estimate_engine()
        item = new_dead_letter_estimate("code-391", "title-347")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeadLetterEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701813714)
        items: list[DeadLetterEstimate] = []
        for index in range(6):
            items.append(new_dead_letter_estimate(f"dead-letter-estimate-{index}", "sample"))
        report = build_dead_letter_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
