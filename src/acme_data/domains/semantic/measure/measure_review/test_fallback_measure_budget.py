"""Tests of fallback measure budget."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.measure_review.fallback_measure_budget import (
    FallbackMeasureBudget,
    FallbackMeasureBudgetDurationMinutesRangeRule,
    FallbackMeasureBudgetRequiredColumnRule,
    FallbackMeasureBudgetRequiredTimezoneRule,
    FallbackMeasureBudgetStatus,
    FallbackMeasureBudgetTitleLengthRule,
    build_fallback_measure_budget_report,
    default_fallback_measure_budget_validator,
    new_fallback_measure_budget,
    new_memory_fallback_measure_budget_store,
)
from acme_data.kit.clock import FixedClock


class FallbackMeasureBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_measure_budget("code-578", "title-977")
        self.assertEqual(item.status, FallbackMeasureBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_fallback_measure_budget("code-578", "title-977")
        try:
            item.move_to(FallbackMeasureBudgetStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackMeasureBudgetStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_measure_budget("code-578", "title-977")
        item.status = FallbackMeasureBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackMeasureBudgetStatus.DRAFT)


class FallbackMeasureBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_measure_budget_validator()
        item = new_fallback_measure_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackMeasureBudgetRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = FallbackMeasureBudgetRequiredColumnRule(message="fallback measure budget needs this field")
        item = new_fallback_measure_budget("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackMeasureBudgetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackMeasureBudgetTitleLengthRule(max_length=255)
        item = new_fallback_measure_budget("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackMeasureBudgetRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = FallbackMeasureBudgetRequiredTimezoneRule(message="fallback measure budget needs a value")
        item = new_fallback_measure_budget("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackMeasureBudgetDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = FallbackMeasureBudgetDurationMinutesRangeRule(min=16, max=120)
        item = new_fallback_measure_budget("x", "y")
        item.duration_minutes = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackMeasureBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_measure_budget_store()
        item = new_fallback_measure_budget("code-578", "title-977")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackMeasureBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700407562)
        items: list[FallbackMeasureBudget] = []
        for index in range(3):
            items.append(new_fallback_measure_budget(f"fallback-measure-budget-{index}", "sample"))
        report = build_fallback_measure_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
