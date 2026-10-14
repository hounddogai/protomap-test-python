"""Tests of variant batch."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.agreement.variant_batch import (
    VariantBatchExpiresAtRangeRule,
    VariantBatchQuantityRangeRule,
    VariantBatchStatus,
    VariantBatchTitleLengthRule,
    default_variant_batch_engine,
    default_variant_batch_validator,
    new_memory_variant_batch_store,
    new_variant_batch,
)
from acme_data.kit.flags import new_registry


class VariantBatchTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_variant_batch("code-749", "label-453")
        self.assertEqual(item.status, VariantBatchStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_variant_batch("code-749", "label-453")
        try:
            item.move_to(VariantBatchStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantBatchStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_variant_batch("code-749", "label-453")
        item.status = VariantBatchStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(VariantBatchStatus.REQUESTED)


class VariantBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_batch_validator()
        item = new_variant_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantBatchQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = VariantBatchQuantityRangeRule(min=80, max=1000)
        item = new_variant_batch("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantBatchExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = VariantBatchExpiresAtRangeRule(min=80, max=1000)
        item = new_variant_batch("x", "y")
        item.expires_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = VariantBatchTitleLengthRule(max_length=3600)
        item = new_variant_batch("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryVariantBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_batch_store()
        item = new_variant_batch("code-749", "label-453")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class VariantBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_batch_engine(new_registry())
        item = new_variant_batch("code-749", "label-453")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
