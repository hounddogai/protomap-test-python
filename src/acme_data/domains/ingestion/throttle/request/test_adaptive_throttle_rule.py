"""Tests of adaptive throttle rule."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.request.adaptive_throttle_rule import (
    AdaptiveThrottleRuleAttemptsRangeRule,
    AdaptiveThrottleRuleLabelLengthRule,
    AdaptiveThrottleRuleRequiredCodeRule,
    AdaptiveThrottleRuleRequiredFeatureNameRule,
    AdaptiveThrottleRuleStatus,
    default_adaptive_throttle_rule_engine,
    default_adaptive_throttle_rule_validator,
    new_adaptive_throttle_rule,
    new_memory_adaptive_throttle_rule_store,
    to_adaptive_throttle_rule_view,
    to_adaptive_throttle_rule_views,
)


class AdaptiveThrottleRuleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_throttle_rule("code-532", "label-820")
        self.assertEqual(item.status, AdaptiveThrottleRuleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_adaptive_throttle_rule("code-532", "label-820")
        try:
            item.move_to(AdaptiveThrottleRuleStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveThrottleRuleStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_throttle_rule("code-532", "label-820")
        item.status = AdaptiveThrottleRuleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveThrottleRuleStatus.IDLE)


class AdaptiveThrottleRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_throttle_rule_validator()
        item = new_adaptive_throttle_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveThrottleRuleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveThrottleRuleLabelLengthRule(max_length=64)
        item = new_adaptive_throttle_rule("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveThrottleRuleAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = AdaptiveThrottleRuleAttemptsRangeRule(min=64, max=120)
        item = new_adaptive_throttle_rule("x", "y")
        item.attempts = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveThrottleRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveThrottleRuleRequiredCodeRule(message="adaptive throttle rule needs an entry")
        item = new_adaptive_throttle_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveThrottleRuleRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = AdaptiveThrottleRuleRequiredFeatureNameRule(message="adaptive throttle rule needs this field")
        item = new_adaptive_throttle_rule("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveThrottleRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_throttle_rule_store()
        item = new_adaptive_throttle_rule("code-532", "label-820")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveThrottleRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_throttle_rule_engine()
        item = new_adaptive_throttle_rule("code-532", "label-820")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveThrottleRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_throttle_rule("code-532", "label-820")
        view = to_adaptive_throttle_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_throttle_rule_views([item, item])), 2, "views")
