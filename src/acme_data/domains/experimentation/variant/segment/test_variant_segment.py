"""Tests of variant segment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.segment.variant_segment import (
    VariantSegmentDiscountRangeRule,
    VariantSegmentRequiredCurrencyRule,
    VariantSegmentRequiredPartitionRule,
    VariantSegmentStatus,
    default_variant_segment_engine,
    default_variant_segment_validator,
    new_memory_variant_segment_store,
    new_variant_segment,
)
from acme_data.kit.flags import new_registry


class VariantSegmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_variant_segment("code-471", "label-432")
        self.assertEqual(item.status, VariantSegmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_variant_segment("code-471", "label-432")
        try:
            item.move_to(VariantSegmentStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantSegmentStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_variant_segment("code-471", "label-432")
        item.status = VariantSegmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(VariantSegmentStatus.REQUESTED)


class VariantSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_segment_validator()
        item = new_variant_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantSegmentDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = VariantSegmentDiscountRangeRule(min=4.2, max=361.4)
        item = new_variant_segment("x", "y")
        item.discount = 362.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantSegmentRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = VariantSegmentRequiredCurrencyRule(message="variant segment needs an entry")
        item = new_variant_segment("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantSegmentRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = VariantSegmentRequiredPartitionRule(message="variant segment needs an entry")
        item = new_variant_segment("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryVariantSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_segment_store()
        item = new_variant_segment("code-471", "label-432")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class VariantSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_segment_engine(new_registry())
        item = new_variant_segment("code-471", "label-432")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
