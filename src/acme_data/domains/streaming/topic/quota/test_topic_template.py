"""Tests of topic template."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.quota.topic_template import (
    TopicTemplateStatus,
    new_memory_topic_template_store,
    new_topic_template,
    to_topic_template_view,
    to_topic_template_views,
)


class TopicTemplateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_topic_template("code-308", "title-339")
        self.assertEqual(item.status, TopicTemplateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_topic_template("code-308", "title-339")
        try:
            item.move_to(TopicTemplateStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicTemplateStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_topic_template("code-308", "title-339")
        item.status = TopicTemplateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TopicTemplateStatus.NEW)


class MemoryTopicTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_template_store()
        item = new_topic_template("code-308", "title-339")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_template("code-308", "title-339")
        view = to_topic_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_template_views([item, item])), 2, "views")
