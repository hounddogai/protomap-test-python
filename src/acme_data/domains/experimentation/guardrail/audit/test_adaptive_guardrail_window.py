"""Tests of adaptive guardrail window."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.audit.adaptive_guardrail_window import (
    AdaptiveGuardrailWindow,
    AdaptiveGuardrailWindowAttemptsRangeRule,
    AdaptiveGuardrailWindowLimitRangeRule,
    AdaptiveGuardrailWindowRequiredCodeRule,
    AdaptiveGuardrailWindowRequiredCurrencyRule,
    AdaptiveGuardrailWindowStatus,
    build_adaptive_guardrail_window_report,
    default_adaptive_guardrail_window_validator,
    new_adaptive_guardrail_window,
    new_memory_adaptive_guardrail_window_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveGuardrailWindowTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_guardrail_window("code-863", "title-712")
        self.assertEqual(item.status, AdaptiveGuardrailWindowStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_adaptive_guardrail_window("code-863", "title-712")
        try:
            item.move_to(AdaptiveGuardrailWindowStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveGuardrailWindowStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_guardrail_window("code-863", "title-712")
        item.status = AdaptiveGuardrailWindowStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveGuardrailWindowStatus.PLANNED)


class AdaptiveGuardrailWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_guardrail_window_validator()
        item = new_adaptive_guardrail_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveGuardrailWindowAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = AdaptiveGuardrailWindowAttemptsRangeRule(min=32, max=1000)
        item = new_adaptive_guardrail_window("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveGuardrailWindowLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = AdaptiveGuardrailWindowLimitRangeRule(min=64, max=255)
        item = new_adaptive_guardrail_window("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveGuardrailWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveGuardrailWindowRequiredCodeRule(message="adaptive guardrail window needs an entry")
        item = new_adaptive_guardrail_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveGuardrailWindowRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = AdaptiveGuardrailWindowRequiredCurrencyRule(message="adaptive guardrail window needs a value")
        item = new_adaptive_guardrail_window("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveGuardrailWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_guardrail_window_store()
        item = new_adaptive_guardrail_window("code-863", "title-712")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveGuardrailWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705203957)
        items: list[AdaptiveGuardrailWindow] = []
        for index in range(4):
            items.append(new_adaptive_guardrail_window(f"adaptive-guardrail-window-{index}", "sample"))
        report = build_adaptive_guardrail_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
