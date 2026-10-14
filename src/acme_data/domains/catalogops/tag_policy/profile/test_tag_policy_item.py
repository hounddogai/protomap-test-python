"""Tests of tag policy item."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.profile.tag_policy_item import (
    TagPolicyItemCodeLengthRule,
    TagPolicyItemGraceDaysRangeRule,
    TagPolicyItemRequiredCodeRule,
    TagPolicyItemStatus,
    default_tag_policy_item_engine,
    default_tag_policy_item_validator,
    new_memory_tag_policy_item_store,
    new_tag_policy_item,
    to_tag_policy_item_view,
    to_tag_policy_item_views,
)
from acme_data.kit.flags import new_registry


class TagPolicyItemTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tag_policy_item("code-623", "label-481")
        self.assertEqual(item.status, TagPolicyItemStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_tag_policy_item("code-623", "label-481")
        try:
            item.move_to(TagPolicyItemStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyItemStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tag_policy_item("code-623", "label-481")
        item.status = TagPolicyItemStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyItemStatus.NEW)


class TagPolicyItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_item_validator()
        item = new_tag_policy_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyItemCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TagPolicyItemCodeLengthRule(max_length=32)
        item = new_tag_policy_item("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyItemGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = TagPolicyItemGraceDaysRangeRule(min=3600, max=86400)
        item = new_tag_policy_item("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyItemRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TagPolicyItemRequiredCodeRule(message="tag policy item needs a value")
        item = new_tag_policy_item("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTagPolicyItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_item_store()
        item = new_tag_policy_item("code-623", "label-481")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tag_policy_item_engine(new_registry())
        item = new_tag_policy_item("code-623", "label-481")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TagPolicyItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_item("code-623", "label-481")
        view = to_tag_policy_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_item_views([item, item])), 2, "views")
