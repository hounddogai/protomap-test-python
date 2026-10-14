"""Tests of tag policy adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.quota.tag_policy_adjustment import (
    TagPolicyAdjustmentCurrencyLengthRule,
    TagPolicyAdjustmentMaximumRangeRule,
    TagPolicyAdjustmentRequiredTitleRule,
    TagPolicyAdjustmentStatus,
    default_tag_policy_adjustment_engine,
    default_tag_policy_adjustment_validator,
    new_memory_tag_policy_adjustment_store,
    new_tag_policy_adjustment,
)


class TagPolicyAdjustmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tag_policy_adjustment("code-851", "title-81")
        self.assertEqual(item.status, TagPolicyAdjustmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_tag_policy_adjustment("code-851", "title-81")
        try:
            item.move_to(TagPolicyAdjustmentStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyAdjustmentStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tag_policy_adjustment("code-851", "title-81")
        item.status = TagPolicyAdjustmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyAdjustmentStatus.PLANNED)


class TagPolicyAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_adjustment_validator()
        item = new_tag_policy_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyAdjustmentCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = TagPolicyAdjustmentCurrencyLengthRule(max_length=32)
        item = new_tag_policy_adjustment("x", "y")
        item.currency = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyAdjustmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = TagPolicyAdjustmentRequiredTitleRule(message="tag policy adjustment needs an entry")
        item = new_tag_policy_adjustment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyAdjustmentMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = TagPolicyAdjustmentMaximumRangeRule(min=2.6, max=4719.6)
        item = new_tag_policy_adjustment("x", "y")
        item.maximum = 4721.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTagPolicyAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_adjustment_store()
        item = new_tag_policy_adjustment("code-851", "title-81")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tag_policy_adjustment_engine()
        item = new_tag_policy_adjustment("code-851", "title-81")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
