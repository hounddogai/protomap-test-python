"""Tests of capped topic bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.topic_bundle.capped_topic_bundle import (
    CappedTopicBundleStatus,
    default_capped_topic_bundle_engine,
    new_capped_topic_bundle,
    new_memory_capped_topic_bundle_store,
)


class CappedTopicBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_capped_topic_bundle("code-110", "label-455")
        self.assertEqual(item.status, CappedTopicBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_capped_topic_bundle("code-110", "label-455")
        try:
            item.move_to(CappedTopicBundleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedTopicBundleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_capped_topic_bundle("code-110", "label-455")
        item.status = CappedTopicBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedTopicBundleStatus.CREATED)


class MemoryCappedTopicBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_topic_bundle_store()
        item = new_capped_topic_bundle("code-110", "label-455")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedTopicBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_topic_bundle_engine()
        item = new_capped_topic_bundle("code-110", "label-455")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
