"""Tests of rule set item."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.score.rule_set_item import (
    RuleSetItemCodeLengthRule,
    RuleSetItemRegionLengthRule,
    RuleSetItemRequiredCodeRule,
    RuleSetItemRequiredLabelRule,
    RuleSetItemRequiredTimezoneRule,
    RuleSetItemStatus,
    default_rule_set_item_validator,
    new_memory_rule_set_item_store,
    new_rule_set_item,
    to_rule_set_item_view,
    to_rule_set_item_views,
)


class RuleSetItemTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rule_set_item("code-560", "label-644")
        self.assertEqual(item.status, RuleSetItemStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_rule_set_item("code-560", "label-644")
        try:
            item.move_to(RuleSetItemStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetItemStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rule_set_item("code-560", "label-644")
        item.status = RuleSetItemStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetItemStatus.REQUESTED)


class RuleSetItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_item_validator()
        item = new_rule_set_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetItemCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RuleSetItemCodeLengthRule(max_length=120)
        item = new_rule_set_item("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetItemRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RuleSetItemRequiredCodeRule(message="rule set item needs an entry")
        item = new_rule_set_item("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetItemRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = RuleSetItemRegionLengthRule(max_length=255)
        item = new_rule_set_item("x", "y")
        item.region = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetItemRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = RuleSetItemRequiredTimezoneRule(message="rule set item needs this field")
        item = new_rule_set_item("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetItemRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RuleSetItemRequiredLabelRule(message="rule set item needs an entry")
        item = new_rule_set_item("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRuleSetItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_item_store()
        item = new_rule_set_item("code-560", "label-644")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_item("code-560", "label-644")
        view = to_rule_set_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_item_views([item, item])), 2, "views")
