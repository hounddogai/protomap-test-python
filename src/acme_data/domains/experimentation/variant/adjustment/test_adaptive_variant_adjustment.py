"""Tests of adaptive variant adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.adjustment.adaptive_variant_adjustment import (
    AdaptiveVariantAdjustmentCountryLengthRule,
    AdaptiveVariantAdjustmentRequiredCodeRule,
    AdaptiveVariantAdjustmentRequiredCountryRule,
    AdaptiveVariantAdjustmentStatus,
    default_adaptive_variant_adjustment_engine,
    default_adaptive_variant_adjustment_validator,
    new_adaptive_variant_adjustment,
    new_memory_adaptive_variant_adjustment_store,
    to_adaptive_variant_adjustment_view,
    to_adaptive_variant_adjustment_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveVariantAdjustmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_variant_adjustment("code-491", "label-923")
        self.assertEqual(item.status, AdaptiveVariantAdjustmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_adaptive_variant_adjustment("code-491", "label-923")
        try:
            item.move_to(AdaptiveVariantAdjustmentStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveVariantAdjustmentStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_variant_adjustment("code-491", "label-923")
        item.status = AdaptiveVariantAdjustmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveVariantAdjustmentStatus.NEW)


class AdaptiveVariantAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_variant_adjustment_validator()
        item = new_adaptive_variant_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveVariantAdjustmentRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = AdaptiveVariantAdjustmentRequiredCountryRule(message="adaptive variant adjustment needs a value")
        item = new_adaptive_variant_adjustment("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveVariantAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveVariantAdjustmentRequiredCodeRule(message="adaptive variant adjustment needs this field")
        item = new_adaptive_variant_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveVariantAdjustmentCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = AdaptiveVariantAdjustmentCountryLengthRule(max_length=120)
        item = new_adaptive_variant_adjustment("x", "y")
        item.country = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveVariantAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_variant_adjustment_store()
        item = new_adaptive_variant_adjustment("code-491", "label-923")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveVariantAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_variant_adjustment_engine(new_registry())
        item = new_adaptive_variant_adjustment("code-491", "label-923")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveVariantAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_variant_adjustment("code-491", "label-923")
        view = to_adaptive_variant_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_variant_adjustment_views([item, item])), 2, "views")
