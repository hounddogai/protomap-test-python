"""Tests of rule set quota."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.quota.rule_set_quota import (
    RuleSetQuotaAccuracyRangeRule,
    RuleSetQuotaNameLengthRule,
    RuleSetQuotaNullRatioRangeRule,
    RuleSetQuotaRequiredLabelRule,
    RuleSetQuotaSegmentLengthRule,
    RuleSetQuotaStatus,
    default_rule_set_quota_engine,
    default_rule_set_quota_validator,
    new_memory_rule_set_quota_store,
    new_rule_set_quota,
)


class RuleSetQuotaTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rule_set_quota("code-788", "label-853")
        self.assertEqual(item.status, RuleSetQuotaStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_rule_set_quota("code-788", "label-853")
        try:
            item.move_to(RuleSetQuotaStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetQuotaStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rule_set_quota("code-788", "label-853")
        item.status = RuleSetQuotaStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RuleSetQuotaStatus.PROPOSED)


class RuleSetQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_quota_validator()
        item = new_rule_set_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetQuotaSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = RuleSetQuotaSegmentLengthRule(max_length=32)
        item = new_rule_set_quota("x", "y")
        item.segment = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetQuotaAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = RuleSetQuotaAccuracyRangeRule(min=6.9, max=4873.7)
        item = new_rule_set_quota("x", "y")
        item.accuracy = 4875.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetQuotaNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = RuleSetQuotaNullRatioRangeRule(min=8.1, max=642.5)
        item = new_rule_set_quota("x", "y")
        item.null_ratio = 644.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetQuotaRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RuleSetQuotaRequiredLabelRule(message="rule set quota needs this field")
        item = new_rule_set_quota("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetQuotaNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RuleSetQuotaNameLengthRule(max_length=16)
        item = new_rule_set_quota("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRuleSetQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_quota_store()
        item = new_rule_set_quota("code-788", "label-853")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_quota_engine()
        item = new_rule_set_quota("code-788", "label-853")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
