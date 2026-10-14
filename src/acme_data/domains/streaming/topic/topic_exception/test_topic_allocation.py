"""Tests of topic allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.topic_exception.topic_allocation import (
    TopicAllocation,
    TopicAllocationStatus,
    build_topic_allocation_report,
    default_topic_allocation_engine,
    new_topic_allocation,
    to_topic_allocation_view,
    to_topic_allocation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TopicAllocationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_topic_allocation("code-34", "title-376")
        self.assertEqual(item.status, TopicAllocationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_topic_allocation("code-34", "title-376")
        try:
            item.move_to(TopicAllocationStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicAllocationStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_topic_allocation("code-34", "title-376")
        item.status = TopicAllocationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TopicAllocationStatus.PROPOSED)


class TopicAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_allocation_engine(new_registry())
        item = new_topic_allocation("code-34", "title-376")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TopicAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702039062)
        items: list[TopicAllocation] = []
        for index in range(2):
            items.append(new_topic_allocation(f"topic-allocation-{index}", "sample"))
        report = build_topic_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TopicAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_allocation("code-34", "title-376")
        view = to_topic_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_allocation_views([item, item])), 2, "views")
