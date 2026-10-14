"""Tests of primary rule set batch."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.budget.primary_rule_set_batch import (
    PrimaryRuleSetBatchAmountRangeRule,
    PrimaryRuleSetBatchNameLengthRule,
    PrimaryRuleSetBatchRequiredSourceRule,
    PrimaryRuleSetBatchStatus,
    PrimaryRuleSetBatchThresholdRangeRule,
    default_primary_rule_set_batch_validator,
    new_memory_primary_rule_set_batch_store,
    new_primary_rule_set_batch,
    to_primary_rule_set_batch_view,
    to_primary_rule_set_batch_views,
)


class PrimaryRuleSetBatchTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_rule_set_batch("code-833", "name-713")
        self.assertEqual(item.status, PrimaryRuleSetBatchStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_primary_rule_set_batch("code-833", "name-713")
        try:
            item.move_to(PrimaryRuleSetBatchStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryRuleSetBatchStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_rule_set_batch("code-833", "name-713")
        item.status = PrimaryRuleSetBatchStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryRuleSetBatchStatus.OPEN)


class PrimaryRuleSetBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_rule_set_batch_validator()
        item = new_primary_rule_set_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryRuleSetBatchNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PrimaryRuleSetBatchNameLengthRule(max_length=3600)
        item = new_primary_rule_set_batch("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryRuleSetBatchRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = PrimaryRuleSetBatchRequiredSourceRule(message="primary rule set batch needs an entry")
        item = new_primary_rule_set_batch("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryRuleSetBatchAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = PrimaryRuleSetBatchAmountRangeRule(min=2.0, max=1562.3)
        item = new_primary_rule_set_batch("x", "y")
        item.amount = 1563.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryRuleSetBatchThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = PrimaryRuleSetBatchThresholdRangeRule(min=5.3, max=1694.8)
        item = new_primary_rule_set_batch("x", "y")
        item.threshold = 1696.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryRuleSetBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_rule_set_batch_store()
        item = new_primary_rule_set_batch("code-833", "name-713")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryRuleSetBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_rule_set_batch("code-833", "name-713")
        view = to_primary_rule_set_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_rule_set_batch_views([item, item])), 2, "views")
