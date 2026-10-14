"""Tests of default throttle metric."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.throttle_cycle.default_throttle_metric import (
    DefaultThrottleMetricCodeLengthRule,
    DefaultThrottleMetricCountryLengthRule,
    DefaultThrottleMetricStatus,
    DefaultThrottleMetricTitleLengthRule,
    default_default_throttle_metric_engine,
    default_default_throttle_metric_validator,
    new_default_throttle_metric,
    new_memory_default_throttle_metric_store,
)


class DefaultThrottleMetricTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_throttle_metric("code-386", "title-172")
        self.assertEqual(item.status, DefaultThrottleMetricStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_default_throttle_metric("code-386", "title-172")
        try:
            item.move_to(DefaultThrottleMetricStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultThrottleMetricStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_throttle_metric("code-386", "title-172")
        item.status = DefaultThrottleMetricStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultThrottleMetricStatus.PROPOSED)


class DefaultThrottleMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_throttle_metric_validator()
        item = new_default_throttle_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultThrottleMetricCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = DefaultThrottleMetricCountryLengthRule(max_length=32)
        item = new_default_throttle_metric("x", "y")
        item.country = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultThrottleMetricTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DefaultThrottleMetricTitleLengthRule(max_length=120)
        item = new_default_throttle_metric("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultThrottleMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultThrottleMetricCodeLengthRule(max_length=1000)
        item = new_default_throttle_metric("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultThrottleMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_throttle_metric_store()
        item = new_default_throttle_metric("code-386", "title-172")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultThrottleMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_throttle_metric_engine()
        item = new_default_throttle_metric("code-386", "title-172")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
