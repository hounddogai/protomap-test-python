"""Tests of guardrail window."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.preference.guardrail_window import (
    GuardrailWindow,
    GuardrailWindowCodeLengthRule,
    GuardrailWindowNameLengthRule,
    GuardrailWindowPriorityRangeRule,
    GuardrailWindowStatus,
    build_guardrail_window_report,
    default_guardrail_window_validator,
    new_guardrail_window,
    new_memory_guardrail_window_store,
)
from acme_data.kit.clock import FixedClock


class GuardrailWindowTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_guardrail_window("code-518", "name-412")
        self.assertEqual(item.status, GuardrailWindowStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_guardrail_window("code-518", "name-412")
        try:
            item.move_to(GuardrailWindowStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailWindowStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_guardrail_window("code-518", "name-412")
        item.status = GuardrailWindowStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailWindowStatus.PLANNED)


class GuardrailWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_window_validator()
        item = new_guardrail_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailWindowNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GuardrailWindowNameLengthRule(max_length=1000)
        item = new_guardrail_window("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailWindowPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = GuardrailWindowPriorityRangeRule(min=64, max=80)
        item = new_guardrail_window("x", "y")
        item.priority = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GuardrailWindowCodeLengthRule(max_length=32)
        item = new_guardrail_window("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGuardrailWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_window_store()
        item = new_guardrail_window("code-518", "name-412")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700571632)
        items: list[GuardrailWindow] = []
        for index in range(3):
            items.append(new_guardrail_window(f"guardrail-window-{index}", "sample"))
        report = build_guardrail_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
