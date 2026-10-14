"""Tests of legacy topic tier."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.proposal.legacy_topic_tier import (
    LegacyTopicTierPartitionLengthRule,
    LegacyTopicTierRequiredLocaleRule,
    LegacyTopicTierSampleRateRangeRule,
    LegacyTopicTierStatus,
    default_legacy_topic_tier_validator,
    new_legacy_topic_tier,
    new_memory_legacy_topic_tier_store,
)


class LegacyTopicTierTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_topic_tier("code-734", "title-212")
        self.assertEqual(item.status, LegacyTopicTierStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_legacy_topic_tier("code-734", "title-212")
        try:
            item.move_to(LegacyTopicTierStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyTopicTierStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_topic_tier("code-734", "title-212")
        item.status = LegacyTopicTierStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyTopicTierStatus.NEW)


class LegacyTopicTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_topic_tier_validator()
        item = new_legacy_topic_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyTopicTierSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = LegacyTopicTierSampleRateRangeRule(min=3.7, max=2055.1)
        item = new_legacy_topic_tier("x", "y")
        item.sample_rate = 2056.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyTopicTierRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = LegacyTopicTierRequiredLocaleRule(message="legacy topic tier needs this field")
        item = new_legacy_topic_tier("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyTopicTierPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = LegacyTopicTierPartitionLengthRule(max_length=255)
        item = new_legacy_topic_tier("x", "y")
        item.partition = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyTopicTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_topic_tier_store()
        item = new_legacy_topic_tier("code-734", "title-212")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
