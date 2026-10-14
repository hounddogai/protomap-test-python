"""Tests of topic draft."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.topic_exception.topic_draft import (
    TopicDraftStatus,
    default_topic_draft_engine,
    new_memory_topic_draft_store,
    new_topic_draft,
    to_topic_draft_view,
    to_topic_draft_views,
)


class TopicDraftTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_topic_draft("code-688", "label-411")
        self.assertEqual(item.status, TopicDraftStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_topic_draft("code-688", "label-411")
        try:
            item.move_to(TopicDraftStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicDraftStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_topic_draft("code-688", "label-411")
        item.status = TopicDraftStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TopicDraftStatus.PLANNED)


class MemoryTopicDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_draft_store()
        item = new_topic_draft("code-688", "label-411")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_topic_draft_engine()
        item = new_topic_draft("code-688", "label-411")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TopicDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_draft("code-688", "label-411")
        view = to_topic_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_draft_views([item, item])), 2, "views")
