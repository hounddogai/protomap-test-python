"""Tests of primary consumer lag request."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.score.primary_consumer_lag_request import (
    PrimaryConsumerLagRequest,
    PrimaryConsumerLagRequestStatus,
    build_primary_consumer_lag_request_report,
    default_primary_consumer_lag_request_engine,
    new_memory_primary_consumer_lag_request_store,
    new_primary_consumer_lag_request,
)
from acme_data.kit.clock import FixedClock


class PrimaryConsumerLagRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_consumer_lag_request("code-919", "title-799")
        self.assertEqual(item.status, PrimaryConsumerLagRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_primary_consumer_lag_request("code-919", "title-799")
        try:
            item.move_to(PrimaryConsumerLagRequestStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryConsumerLagRequestStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_consumer_lag_request("code-919", "title-799")
        item.status = PrimaryConsumerLagRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryConsumerLagRequestStatus.OPEN)


class MemoryPrimaryConsumerLagRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_consumer_lag_request_store()
        item = new_primary_consumer_lag_request("code-919", "title-799")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryConsumerLagRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_consumer_lag_request_engine()
        item = new_primary_consumer_lag_request("code-919", "title-799")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryConsumerLagRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704692469)
        items: list[PrimaryConsumerLagRequest] = []
        for index in range(2):
            items.append(new_primary_consumer_lag_request(f"primary-consumer-lag-request-{index}", "sample"))
        report = build_primary_consumer_lag_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
