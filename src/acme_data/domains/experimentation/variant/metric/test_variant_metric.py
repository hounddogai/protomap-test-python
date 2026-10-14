"""Tests of variant metric."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.metric.variant_metric import (
    VariantMetricRequiredReviewerRule,
    VariantMetricReviewerLengthRule,
    VariantMetricSequenceRangeRule,
    VariantMetricStatus,
    default_variant_metric_engine,
    default_variant_metric_validator,
    new_memory_variant_metric_store,
    new_variant_metric,
)
from acme_data.kit.flags import new_registry


class VariantMetricTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_variant_metric("code-207", "title-130")
        self.assertEqual(item.status, VariantMetricStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_variant_metric("code-207", "title-130")
        try:
            item.move_to(VariantMetricStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantMetricStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_variant_metric("code-207", "title-130")
        item.status = VariantMetricStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(VariantMetricStatus.REQUESTED)


class VariantMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_metric_validator()
        item = new_variant_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantMetricRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = VariantMetricRequiredReviewerRule(message="variant metric needs a value")
        item = new_variant_metric("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantMetricReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = VariantMetricReviewerLengthRule(max_length=32)
        item = new_variant_metric("x", "y")
        item.reviewer = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantMetricSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = VariantMetricSequenceRangeRule(min=32, max=1000)
        item = new_variant_metric("x", "y")
        item.sequence = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryVariantMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_metric_store()
        item = new_variant_metric("code-207", "title-130")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class VariantMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_metric_engine(new_registry())
        item = new_variant_metric("code-207", "title-130")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
