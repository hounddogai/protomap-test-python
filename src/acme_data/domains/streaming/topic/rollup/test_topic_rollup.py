"""Tests of topic rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.rollup.topic_rollup import TopicRollupStatus, new_topic_rollup


class TopicRollupTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_topic_rollup("code-720", "name-620")
        self.assertEqual(item.status, TopicRollupStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_topic_rollup("code-720", "name-620")
        try:
            item.move_to(TopicRollupStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicRollupStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_topic_rollup("code-720", "name-620")
        item.status = TopicRollupStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TopicRollupStatus.CREATED)
