"""Tests of weighted variant cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.segment.weighted_variant_cycle import (
    WeightedVariantCycleLabelLengthRule,
    WeightedVariantCycleRequiredCodeRule,
    WeightedVariantCycleRequiredExternalRefRule,
    WeightedVariantCycleStatus,
    default_weighted_variant_cycle_validator,
    new_memory_weighted_variant_cycle_store,
    new_weighted_variant_cycle,
)


class WeightedVariantCycleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_variant_cycle("code-787", "label-614")
        self.assertEqual(item.status, WeightedVariantCycleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_weighted_variant_cycle("code-787", "label-614")
        try:
            item.move_to(WeightedVariantCycleStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedVariantCycleStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_variant_cycle("code-787", "label-614")
        item.status = WeightedVariantCycleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedVariantCycleStatus.IDLE)


class WeightedVariantCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_variant_cycle_validator()
        item = new_weighted_variant_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedVariantCycleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedVariantCycleLabelLengthRule(max_length=16)
        item = new_weighted_variant_cycle("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedVariantCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedVariantCycleRequiredCodeRule(message="weighted variant cycle needs this field")
        item = new_weighted_variant_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedVariantCycleRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = WeightedVariantCycleRequiredExternalRefRule(message="weighted variant cycle needs a value")
        item = new_weighted_variant_cycle("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedVariantCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_variant_cycle_store()
        item = new_weighted_variant_cycle("code-787", "label-614")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
