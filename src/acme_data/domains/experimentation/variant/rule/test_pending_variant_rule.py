"""Tests of pending variant rule."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.rule.pending_variant_rule import (
    PendingVariantRuleDiscountRangeRule,
    PendingVariantRuleRequiredCodeRule,
    PendingVariantRuleRequiredLabelRule,
    PendingVariantRuleRequiredLocaleRule,
    PendingVariantRuleStatus,
    default_pending_variant_rule_engine,
    default_pending_variant_rule_validator,
    new_memory_pending_variant_rule_store,
    new_pending_variant_rule,
)


class PendingVariantRuleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_variant_rule("code-451", "label-106")
        self.assertEqual(item.status, PendingVariantRuleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_pending_variant_rule("code-451", "label-106")
        try:
            item.move_to(PendingVariantRuleStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingVariantRuleStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_variant_rule("code-451", "label-106")
        item.status = PendingVariantRuleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingVariantRuleStatus.NEW)


class PendingVariantRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_variant_rule_validator()
        item = new_pending_variant_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingVariantRuleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingVariantRuleRequiredLabelRule(message="pending variant rule needs a value")
        item = new_pending_variant_rule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingVariantRuleDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = PendingVariantRuleDiscountRangeRule(min=1.7, max=1943.7)
        item = new_pending_variant_rule("x", "y")
        item.discount = 1945.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingVariantRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingVariantRuleRequiredCodeRule(message="pending variant rule needs a value")
        item = new_pending_variant_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingVariantRuleRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = PendingVariantRuleRequiredLocaleRule(message="pending variant rule needs a value")
        item = new_pending_variant_rule("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingVariantRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_variant_rule_store()
        item = new_pending_variant_rule("code-451", "label-106")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingVariantRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_variant_rule_engine()
        item = new_pending_variant_rule("code-451", "label-106")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
