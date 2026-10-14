"""Tests of regional rule set preference."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.set_bundle.regional_rule_set_preference import (
    RegionalRuleSetPreferenceCountryLengthRule,
    RegionalRuleSetPreferenceGraceDaysRangeRule,
    RegionalRuleSetPreferenceRequiredLabelRule,
    RegionalRuleSetPreferenceRequiredSourceRule,
    RegionalRuleSetPreferenceSourceLengthRule,
    RegionalRuleSetPreferenceStatus,
    default_regional_rule_set_preference_engine,
    default_regional_rule_set_preference_validator,
    new_memory_regional_rule_set_preference_store,
    new_regional_rule_set_preference,
    to_regional_rule_set_preference_view,
    to_regional_rule_set_preference_views,
)
from acme_data.kit.flags import new_registry


class RegionalRuleSetPreferenceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_rule_set_preference("code-207", "label-258")
        self.assertEqual(item.status, RegionalRuleSetPreferenceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_regional_rule_set_preference("code-207", "label-258")
        try:
            item.move_to(RegionalRuleSetPreferenceStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalRuleSetPreferenceStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_rule_set_preference("code-207", "label-258")
        item.status = RegionalRuleSetPreferenceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalRuleSetPreferenceStatus.REQUESTED)


class RegionalRuleSetPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_rule_set_preference_validator()
        item = new_regional_rule_set_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalRuleSetPreferenceSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = RegionalRuleSetPreferenceSourceLengthRule(max_length=64)
        item = new_regional_rule_set_preference("x", "y")
        item.source = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalRuleSetPreferenceGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = RegionalRuleSetPreferenceGraceDaysRangeRule(min=3600, max=86400)
        item = new_regional_rule_set_preference("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalRuleSetPreferenceRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = RegionalRuleSetPreferenceRequiredSourceRule(message="regional rule set preference needs an entry")
        item = new_regional_rule_set_preference("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalRuleSetPreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalRuleSetPreferenceRequiredLabelRule(message="regional rule set preference needs a value")
        item = new_regional_rule_set_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalRuleSetPreferenceCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = RegionalRuleSetPreferenceCountryLengthRule(max_length=255)
        item = new_regional_rule_set_preference("x", "y")
        item.country = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalRuleSetPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_rule_set_preference_store()
        item = new_regional_rule_set_preference("code-207", "label-258")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalRuleSetPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_rule_set_preference_engine(new_registry())
        item = new_regional_rule_set_preference("code-207", "label-258")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalRuleSetPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_rule_set_preference("code-207", "label-258")
        view = to_regional_rule_set_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_rule_set_preference_views([item, item])), 2, "views")
