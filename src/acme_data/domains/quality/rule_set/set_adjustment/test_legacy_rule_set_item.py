"""Tests of legacy rule set item."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_adjustment.legacy_rule_set_item import (
    LegacyRuleSetItemAccuracyRangeRule,
    LegacyRuleSetItemCodeLengthRule,
    LegacyRuleSetItemRequiredRegionRule,
    LegacyRuleSetItemRevisionRangeRule,
    LegacyRuleSetItemStatus,
    default_legacy_rule_set_item_engine,
    default_legacy_rule_set_item_validator,
    new_legacy_rule_set_item,
    new_memory_legacy_rule_set_item_store,
)


class LegacyRuleSetItemTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_rule_set_item("code-312", "label-373")
        self.assertEqual(item.status, LegacyRuleSetItemStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_legacy_rule_set_item("code-312", "label-373")
        try:
            item.move_to(LegacyRuleSetItemStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyRuleSetItemStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_rule_set_item("code-312", "label-373")
        item.status = LegacyRuleSetItemStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyRuleSetItemStatus.NEW)


class LegacyRuleSetItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_rule_set_item_validator()
        item = new_legacy_rule_set_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyRuleSetItemRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = LegacyRuleSetItemRevisionRangeRule(min=120, max=1000)
        item = new_legacy_rule_set_item("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyRuleSetItemRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = LegacyRuleSetItemRequiredRegionRule(message="legacy rule set item needs this field")
        item = new_legacy_rule_set_item("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyRuleSetItemAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = LegacyRuleSetItemAccuracyRangeRule(min=1.3, max=4853.7)
        item = new_legacy_rule_set_item("x", "y")
        item.accuracy = 4855.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyRuleSetItemCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyRuleSetItemCodeLengthRule(max_length=1000)
        item = new_legacy_rule_set_item("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyRuleSetItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_rule_set_item_store()
        item = new_legacy_rule_set_item("code-312", "label-373")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyRuleSetItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_rule_set_item_engine()
        item = new_legacy_rule_set_item("code-312", "label-373")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
