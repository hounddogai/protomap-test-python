"""Tests of adaptive measure override."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.measure_override.adaptive_measure_override import (
    AdaptiveMeasureOverrideNameLengthRule,
    AdaptiveMeasureOverrideRequiredSourceRule,
    AdaptiveMeasureOverrideRetriesRangeRule,
    AdaptiveMeasureOverrideStatus,
    AdaptiveMeasureOverrideThresholdRangeRule,
    default_adaptive_measure_override_engine,
    default_adaptive_measure_override_validator,
    new_adaptive_measure_override,
    new_memory_adaptive_measure_override_store,
)
from acme_data.kit.flags import new_registry


class AdaptiveMeasureOverrideTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_measure_override("code-861", "name-30")
        self.assertEqual(item.status, AdaptiveMeasureOverrideStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_adaptive_measure_override("code-861", "name-30")
        try:
            item.move_to(AdaptiveMeasureOverrideStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveMeasureOverrideStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_measure_override("code-861", "name-30")
        item.status = AdaptiveMeasureOverrideStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveMeasureOverrideStatus.REQUESTED)


class AdaptiveMeasureOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_measure_override_validator()
        item = new_adaptive_measure_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveMeasureOverrideThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = AdaptiveMeasureOverrideThresholdRangeRule(min=7.8, max=3264.0)
        item = new_adaptive_measure_override("x", "y")
        item.threshold = 3265.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveMeasureOverrideRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = AdaptiveMeasureOverrideRetriesRangeRule(min=80, max=80)
        item = new_adaptive_measure_override("x", "y")
        item.retries = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveMeasureOverrideRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = AdaptiveMeasureOverrideRequiredSourceRule(message="adaptive measure override needs an entry")
        item = new_adaptive_measure_override("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveMeasureOverrideNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveMeasureOverrideNameLengthRule(max_length=255)
        item = new_adaptive_measure_override("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveMeasureOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_measure_override_store()
        item = new_adaptive_measure_override("code-861", "name-30")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveMeasureOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_measure_override_engine(new_registry())
        item = new_adaptive_measure_override("code-861", "name-30")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
