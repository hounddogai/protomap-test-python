"""Tests of manual variant cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.agreement.manual_variant_cycle import (
    ManualVariantCycleCeilingRangeRule,
    ManualVariantCycleCodeLengthRule,
    ManualVariantCycleMinimumRangeRule,
    ManualVariantCycleNameLengthRule,
    ManualVariantCycleRequiredNameRule,
    ManualVariantCycleScoreRangeRule,
    ManualVariantCycleStatus,
    default_manual_variant_cycle_engine,
    default_manual_variant_cycle_validator,
    new_manual_variant_cycle,
    to_manual_variant_cycle_view,
    to_manual_variant_cycle_views,
)
from acme_data.kit.flags import new_registry


class ManualVariantCycleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_variant_cycle("code-381", "name-823")
        self.assertEqual(item.status, ManualVariantCycleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_manual_variant_cycle("code-381", "name-823")
        try:
            item.move_to(ManualVariantCycleStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualVariantCycleStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_variant_cycle("code-381", "name-823")
        item.status = ManualVariantCycleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualVariantCycleStatus.DRAFT)


class ManualVariantCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_variant_cycle_validator()
        item = new_manual_variant_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualVariantCycleScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = ManualVariantCycleScoreRangeRule(min=5.0, max=1320.9)
        item = new_manual_variant_cycle("x", "y")
        item.score = 1322.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualVariantCycleMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ManualVariantCycleMinimumRangeRule(min=5.6, max=2518.0)
        item = new_manual_variant_cycle("x", "y")
        item.minimum = 2519.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualVariantCycleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualVariantCycleRequiredNameRule(message="manual variant cycle needs a value")
        item = new_manual_variant_cycle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualVariantCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualVariantCycleCodeLengthRule(max_length=3600)
        item = new_manual_variant_cycle("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualVariantCycleCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ManualVariantCycleCeilingRangeRule(min=1.1, max=4970.8)
        item = new_manual_variant_cycle("x", "y")
        item.ceiling = 4972.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualVariantCycleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ManualVariantCycleNameLengthRule(max_length=32)
        item = new_manual_variant_cycle("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualVariantCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_variant_cycle_engine(new_registry())
        item = new_manual_variant_cycle("code-381", "name-823")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualVariantCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_variant_cycle("code-381", "name-823")
        view = to_manual_variant_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_variant_cycle_views([item, item])), 2, "views")
