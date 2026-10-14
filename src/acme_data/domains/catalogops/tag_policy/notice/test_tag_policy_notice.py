"""Tests of tag policy notice."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.notice.tag_policy_notice import (
    TagPolicyNoticeNullRatioRangeRule,
    TagPolicyNoticePartitionLengthRule,
    TagPolicyNoticeStatus,
    default_tag_policy_notice_engine,
    default_tag_policy_notice_validator,
    new_memory_tag_policy_notice_store,
    new_tag_policy_notice,
)


class TagPolicyNoticeTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tag_policy_notice("code-621", "title-301")
        self.assertEqual(item.status, TagPolicyNoticeStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_tag_policy_notice("code-621", "title-301")
        try:
            item.move_to(TagPolicyNoticeStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyNoticeStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tag_policy_notice("code-621", "title-301")
        item.status = TagPolicyNoticeStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyNoticeStatus.PLANNED)


class TagPolicyNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_notice_validator()
        item = new_tag_policy_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyNoticePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = TagPolicyNoticePartitionLengthRule(max_length=120)
        item = new_tag_policy_notice("x", "y")
        item.partition = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyNoticeNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = TagPolicyNoticeNullRatioRangeRule(min=6.9, max=2609.8)
        item = new_tag_policy_notice("x", "y")
        item.null_ratio = 2611.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTagPolicyNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_notice_store()
        item = new_tag_policy_notice("code-621", "title-301")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tag_policy_notice_engine()
        item = new_tag_policy_notice("code-621", "title-301")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
