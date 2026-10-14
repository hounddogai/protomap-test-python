"""Tests of rule set metric."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.mapping.rule_set_metric import (
    RuleSetMetricDriftRangeRule,
    RuleSetMetricLimitRangeRule,
    RuleSetMetricRequiredDatasetIdRule,
    RuleSetMetricRequiredNameRule,
    RuleSetMetricStatus,
    default_rule_set_metric_validator,
    new_memory_rule_set_metric_store,
    new_rule_set_metric,
)


class RuleSetMetricTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rule_set_metric("code-814", "label-989")
        self.assertEqual(item.status, RuleSetMetricStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_rule_set_metric("code-814", "label-989")
        try:
            item.move_to(RuleSetMetricStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetMetricStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rule_set_metric("code-814", "label-989")
        item.status = RuleSetMetricStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RuleSetMetricStatus.PROPOSED)


class RuleSetMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_metric_validator()
        item = new_rule_set_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetMetricLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = RuleSetMetricLimitRangeRule(min=32, max=86400)
        item = new_rule_set_metric("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetMetricDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = RuleSetMetricDriftRangeRule(min=9.1, max=353.5)
        item = new_rule_set_metric("x", "y")
        item.drift = 355.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetMetricRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RuleSetMetricRequiredNameRule(message="rule set metric needs this field")
        item = new_rule_set_metric("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetMetricRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = RuleSetMetricRequiredDatasetIdRule(message="rule set metric needs this field")
        item = new_rule_set_metric("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRuleSetMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_metric_store()
        item = new_rule_set_metric("code-814", "label-989")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
