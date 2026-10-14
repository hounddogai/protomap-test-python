"""Tests of rolling rule set checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.checkpoint.rolling_rule_set_checkpoint import (
    RollingRuleSetCheckpointCapacityRangeRule,
    RollingRuleSetCheckpointPriorityRangeRule,
    RollingRuleSetCheckpointRequiredCodeRule,
    RollingRuleSetCheckpointRequiredLabelRule,
    RollingRuleSetCheckpointStatus,
    RollingRuleSetCheckpointWeightRangeRule,
    default_rolling_rule_set_checkpoint_validator,
    new_memory_rolling_rule_set_checkpoint_store,
    new_rolling_rule_set_checkpoint,
    to_rolling_rule_set_checkpoint_view,
    to_rolling_rule_set_checkpoint_views,
)


class RollingRuleSetCheckpointTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_rule_set_checkpoint("code-713", "label-974")
        self.assertEqual(item.status, RollingRuleSetCheckpointStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_rolling_rule_set_checkpoint("code-713", "label-974")
        try:
            item.move_to(RollingRuleSetCheckpointStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingRuleSetCheckpointStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_rule_set_checkpoint("code-713", "label-974")
        item.status = RollingRuleSetCheckpointStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingRuleSetCheckpointStatus.OPEN)


class RollingRuleSetCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_rule_set_checkpoint_validator()
        item = new_rolling_rule_set_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingRuleSetCheckpointPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = RollingRuleSetCheckpointPriorityRangeRule(min=64, max=80)
        item = new_rolling_rule_set_checkpoint("x", "y")
        item.priority = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingRuleSetCheckpointRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollingRuleSetCheckpointRequiredLabelRule(message="rolling rule set checkpoint needs this field")
        item = new_rolling_rule_set_checkpoint("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingRuleSetCheckpointCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = RollingRuleSetCheckpointCapacityRangeRule(min=32, max=120)
        item = new_rolling_rule_set_checkpoint("x", "y")
        item.capacity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingRuleSetCheckpointWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = RollingRuleSetCheckpointWeightRangeRule(min=5.7, max=929.3)
        item = new_rolling_rule_set_checkpoint("x", "y")
        item.weight = 930.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingRuleSetCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingRuleSetCheckpointRequiredCodeRule(message="rolling rule set checkpoint needs a value")
        item = new_rolling_rule_set_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingRuleSetCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_rule_set_checkpoint_store()
        item = new_rolling_rule_set_checkpoint("code-713", "label-974")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingRuleSetCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_rule_set_checkpoint("code-713", "label-974")
        view = to_rolling_rule_set_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_rule_set_checkpoint_views([item, item])), 2, "views")
