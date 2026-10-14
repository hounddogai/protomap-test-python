"""Tests of tiered topic group."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.assignment.tiered_topic_group import (
    TieredTopicGroupStatus,
    default_tiered_topic_group_engine,
    new_memory_tiered_topic_group_store,
    new_tiered_topic_group,
)


class TieredTopicGroupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_topic_group("code-374", "name-244")
        self.assertEqual(item.status, TieredTopicGroupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_tiered_topic_group("code-374", "name-244")
        try:
            item.move_to(TieredTopicGroupStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredTopicGroupStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_topic_group("code-374", "name-244")
        item.status = TieredTopicGroupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredTopicGroupStatus.REQUESTED)


class MemoryTieredTopicGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_topic_group_store()
        item = new_tiered_topic_group("code-374", "name-244")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredTopicGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_topic_group_engine()
        item = new_tiered_topic_group("code-374", "name-244")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
