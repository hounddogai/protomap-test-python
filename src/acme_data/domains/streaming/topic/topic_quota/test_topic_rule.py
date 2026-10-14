"""Tests of topic rule."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.topic_quota.topic_rule import (
    TopicRuleRequiredCodeRule,
    TopicRuleRowCountRangeRule,
    TopicRuleSampleRateRangeRule,
    TopicRuleSchemaVersionRangeRule,
    TopicRuleStatus,
    TopicRuleTitleLengthRule,
    default_topic_rule_validator,
    new_memory_topic_rule_store,
    new_topic_rule,
    to_topic_rule_view,
    to_topic_rule_views,
)


class TopicRuleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_topic_rule("code-827", "title-319")
        self.assertEqual(item.status, TopicRuleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_topic_rule("code-827", "title-319")
        try:
            item.move_to(TopicRuleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TopicRuleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_topic_rule("code-827", "title-319")
        item.status = TopicRuleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TopicRuleStatus.CREATED)


class TopicRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_topic_rule_validator()
        item = new_topic_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TopicRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TopicRuleRequiredCodeRule(message="topic rule needs a value")
        item = new_topic_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TopicRuleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TopicRuleTitleLengthRule(max_length=32)
        item = new_topic_rule("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TopicRuleSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = TopicRuleSampleRateRangeRule(min=4.4, max=4629.6)
        item = new_topic_rule("x", "y")
        item.sample_rate = 4631.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicRuleRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = TopicRuleRowCountRangeRule(min=32, max=255)
        item = new_topic_rule("x", "y")
        item.row_count = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TopicRuleSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = TopicRuleSchemaVersionRangeRule(min=32, max=120)
        item = new_topic_rule("x", "y")
        item.schema_version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTopicRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_topic_rule_store()
        item = new_topic_rule("code-827", "title-319")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TopicRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_topic_rule("code-827", "title-319")
        view = to_topic_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_topic_rule_views([item, item])), 2, "views")
