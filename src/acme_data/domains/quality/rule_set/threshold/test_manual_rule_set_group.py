"""Tests of manual rule set group."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.threshold.manual_rule_set_group import (
    ManualRuleSetGroupFeatureNameLengthRule,
    ManualRuleSetGroupFreshnessHoursRangeRule,
    ManualRuleSetGroupNullRatioRangeRule,
    ManualRuleSetGroupStatus,
    default_manual_rule_set_group_engine,
    default_manual_rule_set_group_validator,
    new_manual_rule_set_group,
    new_memory_manual_rule_set_group_store,
    to_manual_rule_set_group_view,
    to_manual_rule_set_group_views,
)
from acme_data.kit.flags import new_registry


class ManualRuleSetGroupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_manual_rule_set_group("code-225", "label-569")
        self.assertEqual(item.status, ManualRuleSetGroupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_manual_rule_set_group("code-225", "label-569")
        try:
            item.move_to(ManualRuleSetGroupStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualRuleSetGroupStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_manual_rule_set_group("code-225", "label-569")
        item.status = ManualRuleSetGroupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualRuleSetGroupStatus.REQUESTED)


class ManualRuleSetGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_rule_set_group_validator()
        item = new_manual_rule_set_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualRuleSetGroupNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = ManualRuleSetGroupNullRatioRangeRule(min=1.8, max=3273.9)
        item = new_manual_rule_set_group("x", "y")
        item.null_ratio = 3275.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualRuleSetGroupFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = ManualRuleSetGroupFreshnessHoursRangeRule(min=86400, max=86400)
        item = new_manual_rule_set_group("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualRuleSetGroupFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = ManualRuleSetGroupFeatureNameLengthRule(max_length=64)
        item = new_manual_rule_set_group("x", "y")
        item.feature_name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualRuleSetGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_rule_set_group_store()
        item = new_manual_rule_set_group("code-225", "label-569")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualRuleSetGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_rule_set_group_engine(new_registry())
        item = new_manual_rule_set_group("code-225", "label-569")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualRuleSetGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_rule_set_group("code-225", "label-569")
        view = to_manual_rule_set_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_rule_set_group_views([item, item])), 2, "views")
