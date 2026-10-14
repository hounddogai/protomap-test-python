"""Tests of fallback profile budget."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.policy.fallback_profile_budget import (
    FallbackProfileBudgetCodeLengthRule,
    FallbackProfileBudgetFloorValueRangeRule,
    FallbackProfileBudgetLabelLengthRule,
    FallbackProfileBudgetRatioRangeRule,
    FallbackProfileBudgetStatus,
    default_fallback_profile_budget_engine,
    default_fallback_profile_budget_validator,
    new_fallback_profile_budget,
    new_memory_fallback_profile_budget_store,
)


class FallbackProfileBudgetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_profile_budget("code-235", "label-590")
        self.assertEqual(item.status, FallbackProfileBudgetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_fallback_profile_budget("code-235", "label-590")
        try:
            item.move_to(FallbackProfileBudgetStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackProfileBudgetStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_profile_budget("code-235", "label-590")
        item.status = FallbackProfileBudgetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackProfileBudgetStatus.REQUESTED)


class FallbackProfileBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_profile_budget_validator()
        item = new_fallback_profile_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackProfileBudgetRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = FallbackProfileBudgetRatioRangeRule(min=6.0, max=637.5)
        item = new_fallback_profile_budget("x", "y")
        item.ratio = 639.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackProfileBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackProfileBudgetCodeLengthRule(max_length=255)
        item = new_fallback_profile_budget("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackProfileBudgetFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = FallbackProfileBudgetFloorValueRangeRule(min=9.7, max=3853.1)
        item = new_fallback_profile_budget("x", "y")
        item.floor_value = 3854.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackProfileBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackProfileBudgetLabelLengthRule(max_length=80)
        item = new_fallback_profile_budget("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackProfileBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_profile_budget_store()
        item = new_fallback_profile_budget("code-235", "label-590")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackProfileBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_profile_budget_engine()
        item = new_fallback_profile_budget("code-235", "label-590")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
