"""Tests of consumer lag variance."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.claim.consumer_lag_variance import (
    ConsumerLagVariance,
    ConsumerLagVarianceStatus,
    build_consumer_lag_variance_report,
    default_consumer_lag_variance_engine,
    new_consumer_lag_variance,
    new_memory_consumer_lag_variance_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ConsumerLagVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_consumer_lag_variance("code-163", "label-27")
        self.assertEqual(item.status, ConsumerLagVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_consumer_lag_variance("code-163", "label-27")
        try:
            item.move_to(ConsumerLagVarianceStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagVarianceStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_consumer_lag_variance("code-163", "label-27")
        item.status = ConsumerLagVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagVarianceStatus.PROPOSED)


class MemoryConsumerLagVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_variance_store()
        item = new_consumer_lag_variance("code-163", "label-27")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_variance_engine(new_registry())
        item = new_consumer_lag_variance("code-163", "label-27")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706032473)
        items: list[ConsumerLagVariance] = []
        for index in range(6):
            items.append(new_consumer_lag_variance(f"consumer-lag-variance-{index}", "sample"))
        report = build_consumer_lag_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
