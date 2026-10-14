"""Tests of topic quota."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.quota.topic_quota import (
    TopicQuotaStatus,
    new_memory_topic_quota_store,
    new_topic_quota,
)


class TopicQuotaTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_topic_quota("code-119", "label-558")
        self.assertEqual(item.status, TopicQuotaStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_topic_quota("code-119", "label-558")
        try:
            item.move_to(TopicQuotaStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicQuotaStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_topic_quota("code-119", "label-558")
        item.status = TopicQuotaStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TopicQuotaStatus.PROPOSED)


class MemoryTopicQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_quota_store()
        item = new_topic_quota("code-119", "label-558")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
