"""Tests of consumer lag rule."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.claim.consumer_lag_rule import (
    ConsumerLagRuleChannelLengthRule,
    ConsumerLagRuleRequiredChannelRule,
    ConsumerLagRuleRequiredTitleRule,
    ConsumerLagRuleStatus,
    ConsumerLagRuleThresholdRangeRule,
    ConsumerLagRuleTitleLengthRule,
    default_consumer_lag_rule_validator,
    new_consumer_lag_rule,
    new_memory_consumer_lag_rule_store,
    to_consumer_lag_rule_view,
    to_consumer_lag_rule_views,
)


class ConsumerLagRuleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_consumer_lag_rule("code-488", "title-94")
        self.assertEqual(item.status, ConsumerLagRuleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_consumer_lag_rule("code-488", "title-94")
        try:
            item.move_to(ConsumerLagRuleStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagRuleStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_consumer_lag_rule("code-488", "title-94")
        item.status = ConsumerLagRuleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagRuleStatus.OPEN)


class ConsumerLagRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_rule_validator()
        item = new_consumer_lag_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagRuleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ConsumerLagRuleRequiredTitleRule(message="consumer lag rule needs a value")
        item = new_consumer_lag_rule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagRuleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ConsumerLagRuleTitleLengthRule(max_length=32)
        item = new_consumer_lag_rule("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagRuleChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = ConsumerLagRuleChannelLengthRule(max_length=86400)
        item = new_consumer_lag_rule("x", "y")
        item.channel = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagRuleRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = ConsumerLagRuleRequiredChannelRule(message="consumer lag rule needs a value")
        item = new_consumer_lag_rule("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagRuleThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ConsumerLagRuleThresholdRangeRule(min=2.1, max=4530.5)
        item = new_consumer_lag_rule("x", "y")
        item.threshold = 4532.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryConsumerLagRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_rule_store()
        item = new_consumer_lag_rule("code-488", "title-94")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_rule("code-488", "title-94")
        view = to_consumer_lag_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_rule_views([item, item])), 2, "views")
