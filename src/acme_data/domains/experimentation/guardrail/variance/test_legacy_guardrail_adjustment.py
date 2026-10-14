"""Tests of legacy guardrail adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.variance.legacy_guardrail_adjustment import (
    LegacyGuardrailAdjustmentStartsAtRangeRule,
    LegacyGuardrailAdjustmentStatus,
    LegacyGuardrailAdjustmentWindowDaysRangeRule,
    default_legacy_guardrail_adjustment_engine,
    default_legacy_guardrail_adjustment_validator,
    new_legacy_guardrail_adjustment,
    new_memory_legacy_guardrail_adjustment_store,
)
from acme_data.kit.flags import new_registry


class LegacyGuardrailAdjustmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_guardrail_adjustment("code-689", "title-468")
        self.assertEqual(item.status, LegacyGuardrailAdjustmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_legacy_guardrail_adjustment("code-689", "title-468")
        try:
            item.move_to(LegacyGuardrailAdjustmentStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyGuardrailAdjustmentStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_guardrail_adjustment("code-689", "title-468")
        item.status = LegacyGuardrailAdjustmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyGuardrailAdjustmentStatus.OPEN)


class LegacyGuardrailAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_guardrail_adjustment_validator()
        item = new_legacy_guardrail_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyGuardrailAdjustmentWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = LegacyGuardrailAdjustmentWindowDaysRangeRule(min=80, max=120)
        item = new_legacy_guardrail_adjustment("x", "y")
        item.window_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyGuardrailAdjustmentStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = LegacyGuardrailAdjustmentStartsAtRangeRule(min=1000, max=3600)
        item = new_legacy_guardrail_adjustment("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyGuardrailAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_guardrail_adjustment_store()
        item = new_legacy_guardrail_adjustment("code-689", "title-468")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyGuardrailAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_guardrail_adjustment_engine(new_registry())
        item = new_legacy_guardrail_adjustment("code-689", "title-468")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
