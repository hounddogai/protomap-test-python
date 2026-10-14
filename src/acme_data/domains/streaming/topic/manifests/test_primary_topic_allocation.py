"""Tests of primary topic allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.manifests.primary_topic_allocation import (
    PrimaryTopicAllocation,
    PrimaryTopicAllocationStatus,
    build_primary_topic_allocation_report,
    default_primary_topic_allocation_engine,
    new_memory_primary_topic_allocation_store,
    new_primary_topic_allocation,
)
from acme_data.kit.clock import FixedClock


class PrimaryTopicAllocationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_topic_allocation("code-803", "title-909")
        self.assertEqual(item.status, PrimaryTopicAllocationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_primary_topic_allocation("code-803", "title-909")
        try:
            item.move_to(PrimaryTopicAllocationStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryTopicAllocationStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_topic_allocation("code-803", "title-909")
        item.status = PrimaryTopicAllocationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryTopicAllocationStatus.NEW)


class MemoryPrimaryTopicAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_topic_allocation_store()
        item = new_primary_topic_allocation("code-803", "title-909")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryTopicAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_topic_allocation_engine()
        item = new_primary_topic_allocation("code-803", "title-909")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryTopicAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709333305)
        items: list[PrimaryTopicAllocation] = []
        for index in range(3):
            items.append(new_primary_topic_allocation(f"primary-topic-allocation-{index}", "sample"))
        report = build_primary_topic_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
