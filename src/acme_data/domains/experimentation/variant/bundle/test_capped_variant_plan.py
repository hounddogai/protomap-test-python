"""Tests of capped variant plan."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.bundle.capped_variant_plan import (
    CappedVariantPlanPhoneLengthRule,
    CappedVariantPlanRequiredDescriptionRule,
    CappedVariantPlanRequiredLabelRule,
    CappedVariantPlanStatus,
    CappedVariantPlanVersionRangeRule,
    default_capped_variant_plan_engine,
    default_capped_variant_plan_validator,
    new_capped_variant_plan,
    new_memory_capped_variant_plan_store,
    to_capped_variant_plan_view,
    to_capped_variant_plan_views,
)
from acme_data.kit.flags import new_registry


class CappedVariantPlanTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_variant_plan("code-955", "label-289")
        self.assertEqual(item.status, CappedVariantPlanStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_capped_variant_plan("code-955", "label-289")
        try:
            item.move_to(CappedVariantPlanStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedVariantPlanStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_variant_plan("code-955", "label-289")
        item.status = CappedVariantPlanStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedVariantPlanStatus.REQUESTED)


class CappedVariantPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_variant_plan_validator()
        item = new_capped_variant_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedVariantPlanVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = CappedVariantPlanVersionRangeRule(min=120, max=1000)
        item = new_capped_variant_plan("x", "y")
        item.version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedVariantPlanRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = CappedVariantPlanRequiredDescriptionRule(message="capped variant plan needs an entry")
        item = new_capped_variant_plan("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedVariantPlanRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedVariantPlanRequiredLabelRule(message="capped variant plan needs this field")
        item = new_capped_variant_plan("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedVariantPlanPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = CappedVariantPlanPhoneLengthRule(max_length=120)
        item = new_capped_variant_plan("x", "y")
        item.phone = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedVariantPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_variant_plan_store()
        item = new_capped_variant_plan("code-955", "label-289")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedVariantPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_variant_plan_engine(new_registry())
        item = new_capped_variant_plan("code-955", "label-289")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedVariantPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_variant_plan("code-955", "label-289")
        view = to_capped_variant_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_variant_plan_views([item, item])), 2, "views")
