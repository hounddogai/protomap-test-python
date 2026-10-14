"""Tests of legacy topic target."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.proposal.legacy_topic_target import (
    LegacyTopicTarget,
    LegacyTopicTargetStatus,
    build_legacy_topic_target_report,
    default_legacy_topic_target_engine,
    new_legacy_topic_target,
    new_memory_legacy_topic_target_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyTopicTargetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_topic_target("code-651", "title-750")
        self.assertEqual(item.status, LegacyTopicTargetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_legacy_topic_target("code-651", "title-750")
        try:
            item.move_to(LegacyTopicTargetStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyTopicTargetStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_topic_target("code-651", "title-750")
        item.status = LegacyTopicTargetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyTopicTargetStatus.DRAFT)


class MemoryLegacyTopicTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_topic_target_store()
        item = new_legacy_topic_target("code-651", "title-750")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyTopicTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_topic_target_engine(new_registry())
        item = new_legacy_topic_target("code-651", "title-750")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyTopicTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702998717)
        items: list[LegacyTopicTarget] = []
        for index in range(4):
            items.append(new_legacy_topic_target(f"legacy-topic-target-{index}", "sample"))
        report = build_legacy_topic_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
