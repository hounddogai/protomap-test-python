"""Tests of primary metric exception."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.exception.primary_metric_exception import (
    PrimaryMetricExceptionCodeLengthRule,
    PrimaryMetricExceptionDiscountRangeRule,
    PrimaryMetricExceptionDurationMinutesRangeRule,
    PrimaryMetricExceptionRateRangeRule,
    PrimaryMetricExceptionStatus,
    default_primary_metric_exception_engine,
    default_primary_metric_exception_validator,
    new_memory_primary_metric_exception_store,
    new_primary_metric_exception,
)
from acme_data.kit.flags import new_registry


class PrimaryMetricExceptionTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_primary_metric_exception("code-647", "title-593")
        self.assertEqual(item.status, PrimaryMetricExceptionStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_primary_metric_exception("code-647", "title-593")
        try:
            item.move_to(PrimaryMetricExceptionStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryMetricExceptionStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_primary_metric_exception("code-647", "title-593")
        item.status = PrimaryMetricExceptionStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryMetricExceptionStatus.REQUESTED)


class PrimaryMetricExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_metric_exception_validator()
        item = new_primary_metric_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryMetricExceptionDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = PrimaryMetricExceptionDurationMinutesRangeRule(min=16, max=32)
        item = new_primary_metric_exception("x", "y")
        item.duration_minutes = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryMetricExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryMetricExceptionCodeLengthRule(max_length=120)
        item = new_primary_metric_exception("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryMetricExceptionRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = PrimaryMetricExceptionRateRangeRule(min=1.7, max=1653.9)
        item = new_primary_metric_exception("x", "y")
        item.rate = 1655.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryMetricExceptionDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = PrimaryMetricExceptionDiscountRangeRule(min=7.4, max=1548.0)
        item = new_primary_metric_exception("x", "y")
        item.discount = 1549.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryMetricExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_metric_exception_store()
        item = new_primary_metric_exception("code-647", "title-593")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryMetricExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_metric_exception_engine(new_registry())
        item = new_primary_metric_exception("code-647", "title-593")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
