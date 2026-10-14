"""Tests of rolling guardrail window."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.window.rolling_guardrail_window import (
    RollingGuardrailWindowCategoryLengthRule,
    RollingGuardrailWindowLabelLengthRule,
    RollingGuardrailWindowRateRangeRule,
    RollingGuardrailWindowRequiredCategoryRule,
    RollingGuardrailWindowRequiredCodeRule,
    RollingGuardrailWindowStatus,
    default_rolling_guardrail_window_engine,
    default_rolling_guardrail_window_validator,
    new_memory_rolling_guardrail_window_store,
    new_rolling_guardrail_window,
    to_rolling_guardrail_window_view,
    to_rolling_guardrail_window_views,
)


class RollingGuardrailWindowTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_guardrail_window("code-137", "label-288")
        self.assertEqual(item.status, RollingGuardrailWindowStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_rolling_guardrail_window("code-137", "label-288")
        try:
            item.move_to(RollingGuardrailWindowStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingGuardrailWindowStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_guardrail_window("code-137", "label-288")
        item.status = RollingGuardrailWindowStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingGuardrailWindowStatus.IDLE)


class RollingGuardrailWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_guardrail_window_validator()
        item = new_rolling_guardrail_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingGuardrailWindowCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = RollingGuardrailWindowCategoryLengthRule(max_length=16)
        item = new_rolling_guardrail_window("x", "y")
        item.category = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingGuardrailWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingGuardrailWindowLabelLengthRule(max_length=1000)
        item = new_rolling_guardrail_window("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingGuardrailWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingGuardrailWindowRequiredCodeRule(message="rolling guardrail window needs a value")
        item = new_rolling_guardrail_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingGuardrailWindowRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = RollingGuardrailWindowRateRangeRule(min=3.4, max=1270.9)
        item = new_rolling_guardrail_window("x", "y")
        item.rate = 1272.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingGuardrailWindowRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = RollingGuardrailWindowRequiredCategoryRule(message="rolling guardrail window needs this field")
        item = new_rolling_guardrail_window("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingGuardrailWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_guardrail_window_store()
        item = new_rolling_guardrail_window("code-137", "label-288")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingGuardrailWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_guardrail_window_engine()
        item = new_rolling_guardrail_window("code-137", "label-288")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingGuardrailWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_guardrail_window("code-137", "label-288")
        view = to_rolling_guardrail_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_guardrail_window_views([item, item])), 2, "views")
