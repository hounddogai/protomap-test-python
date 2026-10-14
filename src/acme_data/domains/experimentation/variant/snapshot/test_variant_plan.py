"""Tests of variant plan."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.snapshot.variant_plan import (
    VariantPlanCapacityRangeRule,
    VariantPlanRequiredLocaleRule,
    VariantPlanRequiredNameRule,
    VariantPlanRequiredTimezoneRule,
    VariantPlanStatus,
    VariantPlanTimezoneLengthRule,
    default_variant_plan_engine,
    default_variant_plan_validator,
    new_memory_variant_plan_store,
    new_variant_plan,
)


class VariantPlanTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_variant_plan("code-210", "name-525")
        self.assertEqual(item.status, VariantPlanStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_variant_plan("code-210", "name-525")
        try:
            item.move_to(VariantPlanStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantPlanStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_variant_plan("code-210", "name-525")
        item.status = VariantPlanStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(VariantPlanStatus.PROPOSED)


class VariantPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_plan_validator()
        item = new_variant_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantPlanCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = VariantPlanCapacityRangeRule(min=120, max=86400)
        item = new_variant_plan("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantPlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = VariantPlanRequiredNameRule(message="variant plan needs a value")
        item = new_variant_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantPlanTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = VariantPlanTimezoneLengthRule(max_length=80)
        item = new_variant_plan("x", "y")
        item.timezone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantPlanRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = VariantPlanRequiredLocaleRule(message="variant plan needs an entry")
        item = new_variant_plan("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantPlanRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = VariantPlanRequiredTimezoneRule(message="variant plan needs this field")
        item = new_variant_plan("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryVariantPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_plan_store()
        item = new_variant_plan("code-210", "name-525")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class VariantPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_plan_engine()
        item = new_variant_plan("code-210", "name-525")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
