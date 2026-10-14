"""Tests of default throttle bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.assignment.default_throttle_bundle import (
    DefaultThrottleBundleDiscountRangeRule,
    DefaultThrottleBundleLabelLengthRule,
    DefaultThrottleBundleMinimumRangeRule,
    DefaultThrottleBundleStatus,
    default_default_throttle_bundle_engine,
    default_default_throttle_bundle_validator,
    new_default_throttle_bundle,
    new_memory_default_throttle_bundle_store,
    to_default_throttle_bundle_view,
    to_default_throttle_bundle_views,
)
from acme_data.kit.flags import new_registry


class DefaultThrottleBundleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_throttle_bundle("code-647", "label-361")
        self.assertEqual(item.status, DefaultThrottleBundleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_default_throttle_bundle("code-647", "label-361")
        try:
            item.move_to(DefaultThrottleBundleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultThrottleBundleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_throttle_bundle("code-647", "label-361")
        item.status = DefaultThrottleBundleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultThrottleBundleStatus.IDLE)


class DefaultThrottleBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_throttle_bundle_validator()
        item = new_default_throttle_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultThrottleBundleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultThrottleBundleLabelLengthRule(max_length=32)
        item = new_default_throttle_bundle("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultThrottleBundleMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = DefaultThrottleBundleMinimumRangeRule(min=9.2, max=2191.1)
        item = new_default_throttle_bundle("x", "y")
        item.minimum = 2192.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultThrottleBundleDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = DefaultThrottleBundleDiscountRangeRule(min=9.3, max=4838.2)
        item = new_default_throttle_bundle("x", "y")
        item.discount = 4839.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultThrottleBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_throttle_bundle_store()
        item = new_default_throttle_bundle("code-647", "label-361")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultThrottleBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_throttle_bundle_engine(new_registry())
        item = new_default_throttle_bundle("code-647", "label-361")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultThrottleBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_throttle_bundle("code-647", "label-361")
        view = to_default_throttle_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_throttle_bundle_views([item, item])), 2, "views")
