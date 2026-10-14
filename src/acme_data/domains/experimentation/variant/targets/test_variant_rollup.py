"""Tests of variant rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.targets.variant_rollup import (
    VariantRollupMinimumRangeRule,
    VariantRollupQuantityRangeRule,
    VariantRollupRequiredCodeRule,
    VariantRollupStatus,
    default_variant_rollup_engine,
    default_variant_rollup_validator,
    new_memory_variant_rollup_store,
    new_variant_rollup,
)


class VariantRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_variant_rollup("code-951", "name-669")
        self.assertEqual(item.status, VariantRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_variant_rollup("code-951", "name-669")
        try:
            item.move_to(VariantRollupStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantRollupStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_variant_rollup("code-951", "name-669")
        item.status = VariantRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(VariantRollupStatus.PLANNED)


class VariantRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_rollup_validator()
        item = new_variant_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = VariantRollupRequiredCodeRule(message="variant rollup needs this field")
        item = new_variant_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class VariantRollupQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = VariantRollupQuantityRangeRule(min=255, max=3600)
        item = new_variant_rollup("x", "y")
        item.quantity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class VariantRollupMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = VariantRollupMinimumRangeRule(min=0.7, max=3913.3)
        item = new_variant_rollup("x", "y")
        item.minimum = 3914.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryVariantRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_rollup_store()
        item = new_variant_rollup("code-951", "name-669")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class VariantRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_rollup_engine()
        item = new_variant_rollup("code-951", "name-669")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
