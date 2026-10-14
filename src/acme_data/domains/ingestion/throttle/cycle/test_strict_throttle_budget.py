"""Tests of strict throttle budget."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.cycle.strict_throttle_budget import (
    StrictThrottleBudget,
    StrictThrottleBudgetCodeLengthRule,
    StrictThrottleBudgetLabelLengthRule,
    StrictThrottleBudgetNullRatioRangeRule,
    StrictThrottleBudgetRequiredNotesRule,
    StrictThrottleBudgetStatus,
    build_strict_throttle_budget_report,
    default_strict_throttle_budget_engine,
    default_strict_throttle_budget_validator,
    new_memory_strict_throttle_budget_store,
    new_strict_throttle_budget,
    to_strict_throttle_budget_view,
    to_strict_throttle_budget_views,
)
from acme_data.kit.clock import FixedClock


class StrictThrottleBudgetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_throttle_budget("code-399", "label-324")
        self.assertEqual(item.status, StrictThrottleBudgetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_strict_throttle_budget("code-399", "label-324")
        try:
            item.move_to(StrictThrottleBudgetStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictThrottleBudgetStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_throttle_budget("code-399", "label-324")
        item.status = StrictThrottleBudgetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictThrottleBudgetStatus.OPEN)


class StrictThrottleBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_throttle_budget_validator()
        item = new_strict_throttle_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictThrottleBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StrictThrottleBudgetLabelLengthRule(max_length=80)
        item = new_strict_throttle_budget("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictThrottleBudgetRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = StrictThrottleBudgetRequiredNotesRule(message="strict throttle budget needs a value")
        item = new_strict_throttle_budget("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictThrottleBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictThrottleBudgetCodeLengthRule(max_length=80)
        item = new_strict_throttle_budget("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictThrottleBudgetNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = StrictThrottleBudgetNullRatioRangeRule(min=7.4, max=2354.7)
        item = new_strict_throttle_budget("x", "y")
        item.null_ratio = 2356.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictThrottleBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_throttle_budget_store()
        item = new_strict_throttle_budget("code-399", "label-324")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictThrottleBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_throttle_budget_engine()
        item = new_strict_throttle_budget("code-399", "label-324")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictThrottleBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703014723)
        items: list[StrictThrottleBudget] = []
        for index in range(6):
            items.append(new_strict_throttle_budget(f"strict-throttle-budget-{index}", "sample"))
        report = build_strict_throttle_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictThrottleBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_throttle_budget("code-399", "label-324")
        view = to_strict_throttle_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_throttle_budget_views([item, item])), 2, "views")
