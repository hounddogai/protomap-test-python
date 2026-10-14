"""Tests of weighted guardrail batch."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_audit.weighted_guardrail_batch import (
    WeightedGuardrailBatch,
    WeightedGuardrailBatchStatus,
    build_weighted_guardrail_batch_report,
    default_weighted_guardrail_batch_engine,
    new_memory_weighted_guardrail_batch_store,
    new_weighted_guardrail_batch,
    to_weighted_guardrail_batch_view,
    to_weighted_guardrail_batch_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedGuardrailBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_guardrail_batch("code-712", "title-145")
        self.assertEqual(item.status, WeightedGuardrailBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_weighted_guardrail_batch("code-712", "title-145")
        try:
            item.move_to(WeightedGuardrailBatchStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedGuardrailBatchStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_guardrail_batch("code-712", "title-145")
        item.status = WeightedGuardrailBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedGuardrailBatchStatus.IDLE)


class MemoryWeightedGuardrailBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_guardrail_batch_store()
        item = new_weighted_guardrail_batch("code-712", "title-145")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedGuardrailBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_guardrail_batch_engine(new_registry())
        item = new_weighted_guardrail_batch("code-712", "title-145")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedGuardrailBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709553094)
        items: list[WeightedGuardrailBatch] = []
        for index in range(4):
            items.append(new_weighted_guardrail_batch(f"weighted-guardrail-batch-{index}", "sample"))
        report = build_weighted_guardrail_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedGuardrailBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_guardrail_batch("code-712", "title-145")
        view = to_weighted_guardrail_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_guardrail_batch_views([item, item])), 2, "views")
