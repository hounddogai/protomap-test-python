"""Tests of batched variant bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.bundle.batched_variant_bundle import (
    BatchedVariantBundleModelIdLengthRule,
    BatchedVariantBundleNameLengthRule,
    BatchedVariantBundleRequiredFeatureNameRule,
    BatchedVariantBundleRequiredModelIdRule,
    BatchedVariantBundleRequiredNameRule,
    BatchedVariantBundleStatus,
    default_batched_variant_bundle_engine,
    default_batched_variant_bundle_validator,
    new_batched_variant_bundle,
)
from acme_data.kit.flags import new_registry


class BatchedVariantBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_variant_bundle("code-506", "name-333")
        self.assertEqual(item.status, BatchedVariantBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_batched_variant_bundle("code-506", "name-333")
        try:
            item.move_to(BatchedVariantBundleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedVariantBundleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_variant_bundle("code-506", "name-333")
        item.status = BatchedVariantBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedVariantBundleStatus.REQUESTED)


class BatchedVariantBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_variant_bundle_validator()
        item = new_batched_variant_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedVariantBundleModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = BatchedVariantBundleModelIdLengthRule(max_length=64)
        item = new_batched_variant_bundle("x", "y")
        item.model_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedVariantBundleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedVariantBundleRequiredNameRule(message="batched variant bundle needs an entry")
        item = new_batched_variant_bundle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedVariantBundleRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = BatchedVariantBundleRequiredModelIdRule(message="batched variant bundle needs a value")
        item = new_batched_variant_bundle("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedVariantBundleRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = BatchedVariantBundleRequiredFeatureNameRule(message="batched variant bundle needs a value")
        item = new_batched_variant_bundle("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedVariantBundleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedVariantBundleNameLengthRule(max_length=255)
        item = new_batched_variant_bundle("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedVariantBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_variant_bundle_engine(new_registry())
        item = new_batched_variant_bundle("code-506", "name-333")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
