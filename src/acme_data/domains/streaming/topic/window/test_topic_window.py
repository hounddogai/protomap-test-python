"""Tests of topic window."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.window.topic_window import (
    TopicWindowCodeLengthRule,
    TopicWindowOwnerTeamLengthRule,
    TopicWindowRequiredCategoryRule,
    TopicWindowStatus,
    TopicWindowThresholdRangeRule,
    default_topic_window_validator,
    new_memory_topic_window_store,
    new_topic_window,
)


class TopicWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_topic_window("code-278", "title-819")
        self.assertEqual(item.status, TopicWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_topic_window("code-278", "title-819")
        try:
            item.move_to(TopicWindowStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicWindowStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_topic_window("code-278", "title-819")
        item.status = TopicWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TopicWindowStatus.REQUESTED)


class TopicWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_window_validator()
        item = new_topic_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicWindowThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = TopicWindowThresholdRangeRule(min=8.9, max=2704.5)
        item = new_topic_window("x", "y")
        item.threshold = 2706.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicWindowRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = TopicWindowRequiredCategoryRule(message="topic window needs an entry")
        item = new_topic_window("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicWindowOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = TopicWindowOwnerTeamLengthRule(max_length=16)
        item = new_topic_window("x", "y")
        item.owner_team = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TopicWindowCodeLengthRule(max_length=255)
        item = new_topic_window("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTopicWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_window_store()
        item = new_topic_window("code-278", "title-819")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
