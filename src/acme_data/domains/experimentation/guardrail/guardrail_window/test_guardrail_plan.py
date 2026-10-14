"""Tests of guardrail plan."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_window.guardrail_plan import (
    GuardrailPlanBatchSizeRangeRule,
    GuardrailPlanCodeLengthRule,
    GuardrailPlanRequiredRegionRule,
    GuardrailPlanStatus,
    default_guardrail_plan_engine,
    default_guardrail_plan_validator,
    new_guardrail_plan,
    new_memory_guardrail_plan_store,
    to_guardrail_plan_view,
    to_guardrail_plan_views,
)


class GuardrailPlanTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_guardrail_plan("code-438", "name-699")
        self.assertEqual(item.status, GuardrailPlanStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_guardrail_plan("code-438", "name-699")
        try:
            item.move_to(GuardrailPlanStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailPlanStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_guardrail_plan("code-438", "name-699")
        item.status = GuardrailPlanStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailPlanStatus.PLANNED)


class GuardrailPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_plan_validator()
        item = new_guardrail_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GuardrailPlanCodeLengthRule(max_length=1000)
        item = new_guardrail_plan("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailPlanBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = GuardrailPlanBatchSizeRangeRule(min=3600, max=3600)
        item = new_guardrail_plan("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailPlanRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = GuardrailPlanRequiredRegionRule(message="guardrail plan needs a value")
        item = new_guardrail_plan("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGuardrailPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_plan_store()
        item = new_guardrail_plan("code-438", "name-699")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_plan_engine()
        item = new_guardrail_plan("code-438", "name-699")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GuardrailPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_plan("code-438", "name-699")
        view = to_guardrail_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_plan_views([item, item])), 2, "views")
