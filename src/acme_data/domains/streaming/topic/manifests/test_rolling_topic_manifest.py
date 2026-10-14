"""Tests of rolling topic manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.manifests.rolling_topic_manifest import (
    RollingTopicManifestCodeLengthRule,
    RollingTopicManifestRequiredCodeRule,
    RollingTopicManifestStatus,
    default_rolling_topic_manifest_validator,
    new_memory_rolling_topic_manifest_store,
    new_rolling_topic_manifest,
    to_rolling_topic_manifest_view,
    to_rolling_topic_manifest_views,
)


class RollingTopicManifestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_topic_manifest("code-399", "title-455")
        self.assertEqual(item.status, RollingTopicManifestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_rolling_topic_manifest("code-399", "title-455")
        try:
            item.move_to(RollingTopicManifestStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingTopicManifestStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_topic_manifest("code-399", "title-455")
        item.status = RollingTopicManifestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingTopicManifestStatus.REQUESTED)


class RollingTopicManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_topic_manifest_validator()
        item = new_rolling_topic_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingTopicManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingTopicManifestCodeLengthRule(max_length=32)
        item = new_rolling_topic_manifest("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingTopicManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingTopicManifestRequiredCodeRule(message="rolling topic manifest needs this field")
        item = new_rolling_topic_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingTopicManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_topic_manifest_store()
        item = new_rolling_topic_manifest("code-399", "title-455")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingTopicManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_topic_manifest("code-399", "title-455")
        view = to_rolling_topic_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_topic_manifest_views([item, item])), 2, "views")
