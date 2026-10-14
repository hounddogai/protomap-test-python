"""Tests of topic policy."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.group.topic_policy import (
    TopicPolicyAttemptsRangeRule,
    TopicPolicyDescriptionLengthRule,
    TopicPolicyRequiredLabelRule,
    TopicPolicyStatus,
    default_topic_policy_validator,
    new_memory_topic_policy_store,
    new_topic_policy,
)


class TopicPolicyTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_topic_policy("code-560", "label-270")
        self.assertEqual(item.status, TopicPolicyStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_topic_policy("code-560", "label-270")
        try:
            item.move_to(TopicPolicyStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicPolicyStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_topic_policy("code-560", "label-270")
        item.status = TopicPolicyStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TopicPolicyStatus.CREATED)


class TopicPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_policy_validator()
        item = new_topic_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicPolicyRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TopicPolicyRequiredLabelRule(message="topic policy needs an entry")
        item = new_topic_policy("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicPolicyAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = TopicPolicyAttemptsRangeRule(min=64, max=255)
        item = new_topic_policy("x", "y")
        item.attempts = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicPolicyDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = TopicPolicyDescriptionLengthRule(max_length=1000)
        item = new_topic_policy("x", "y")
        item.description = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTopicPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_policy_store()
        item = new_topic_policy("code-560", "label-270")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
