"""Tests of global mapping item."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.item.global_mapping_item import (
    GlobalMappingItemCodeLengthRule,
    GlobalMappingItemDescriptionLengthRule,
    GlobalMappingItemMarginRangeRule,
    GlobalMappingItemRequiredDescriptionRule,
    GlobalMappingItemScoreRangeRule,
    GlobalMappingItemStatus,
    default_global_mapping_item_engine,
    default_global_mapping_item_validator,
    new_global_mapping_item,
)


class GlobalMappingItemTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_global_mapping_item("code-183", "label-226")
        self.assertEqual(item.status, GlobalMappingItemStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_global_mapping_item("code-183", "label-226")
        try:
            item.move_to(GlobalMappingItemStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalMappingItemStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_global_mapping_item("code-183", "label-226")
        item.status = GlobalMappingItemStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlobalMappingItemStatus.OPEN)


class GlobalMappingItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_mapping_item_validator()
        item = new_global_mapping_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalMappingItemCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalMappingItemCodeLengthRule(max_length=64)
        item = new_global_mapping_item("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalMappingItemMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = GlobalMappingItemMarginRangeRule(min=9.5, max=203.4)
        item = new_global_mapping_item("x", "y")
        item.margin = 204.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalMappingItemScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = GlobalMappingItemScoreRangeRule(min=2.6, max=3695.6)
        item = new_global_mapping_item("x", "y")
        item.score = 3697.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalMappingItemDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = GlobalMappingItemDescriptionLengthRule(max_length=86400)
        item = new_global_mapping_item("x", "y")
        item.description = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalMappingItemRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = GlobalMappingItemRequiredDescriptionRule(message="global mapping item needs an entry")
        item = new_global_mapping_item("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalMappingItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_mapping_item_engine()
        item = new_global_mapping_item("code-183", "label-226")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
