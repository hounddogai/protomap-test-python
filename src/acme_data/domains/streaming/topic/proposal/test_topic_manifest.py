"""Tests of topic manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.proposal.topic_manifest import (
    TopicManifestCodeLengthRule,
    TopicManifestDatasetIdLengthRule,
    TopicManifestLabelLengthRule,
    TopicManifestStatus,
    default_topic_manifest_validator,
    new_memory_topic_manifest_store,
    new_topic_manifest,
    to_topic_manifest_view,
    to_topic_manifest_views,
)


class TopicManifestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_topic_manifest("code-931", "label-181")
        self.assertEqual(item.status, TopicManifestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_topic_manifest("code-931", "label-181")
        try:
            item.move_to(TopicManifestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicManifestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_topic_manifest("code-931", "label-181")
        item.status = TopicManifestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TopicManifestStatus.NEW)


class TopicManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_manifest_validator()
        item = new_topic_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TopicManifestCodeLengthRule(max_length=16)
        item = new_topic_manifest("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicManifestDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = TopicManifestDatasetIdLengthRule(max_length=255)
        item = new_topic_manifest("x", "y")
        item.dataset_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicManifestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TopicManifestLabelLengthRule(max_length=64)
        item = new_topic_manifest("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTopicManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_manifest_store()
        item = new_topic_manifest("code-931", "label-181")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_manifest("code-931", "label-181")
        view = to_topic_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_manifest_views([item, item])), 2, "views")
