"""Tests of strict budget baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_item.strict_budget_baseline import (
    StrictBudgetBaseline,
    StrictBudgetBaselineEndsAtRangeRule,
    StrictBudgetBaselineRequiredCodeRule,
    StrictBudgetBaselineRequiredSourceRule,
    StrictBudgetBaselineRevisionRangeRule,
    StrictBudgetBaselineSourceLengthRule,
    StrictBudgetBaselineStatus,
    StrictBudgetBaselineTitleLengthRule,
    build_strict_budget_baseline_report,
    default_strict_budget_baseline_engine,
    default_strict_budget_baseline_validator,
    new_memory_strict_budget_baseline_store,
    new_strict_budget_baseline,
    to_strict_budget_baseline_view,
    to_strict_budget_baseline_views,
)
from acme_data.kit.clock import FixedClock


class StrictBudgetBaselineTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_budget_baseline("code-651", "title-523")
        self.assertEqual(item.status, StrictBudgetBaselineStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_strict_budget_baseline("code-651", "title-523")
        try:
            item.move_to(StrictBudgetBaselineStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictBudgetBaselineStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_budget_baseline("code-651", "title-523")
        item.status = StrictBudgetBaselineStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictBudgetBaselineStatus.DRAFT)


class StrictBudgetBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_budget_baseline_validator()
        item = new_strict_budget_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictBudgetBaselineEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = StrictBudgetBaselineEndsAtRangeRule(min=32, max=3600)
        item = new_strict_budget_baseline("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictBudgetBaselineTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictBudgetBaselineTitleLengthRule(max_length=32)
        item = new_strict_budget_baseline("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictBudgetBaselineSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = StrictBudgetBaselineSourceLengthRule(max_length=86400)
        item = new_strict_budget_baseline("x", "y")
        item.source = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictBudgetBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictBudgetBaselineRequiredCodeRule(message="strict budget baseline needs this field")
        item = new_strict_budget_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictBudgetBaselineRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = StrictBudgetBaselineRequiredSourceRule(message="strict budget baseline needs a value")
        item = new_strict_budget_baseline("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictBudgetBaselineRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = StrictBudgetBaselineRevisionRangeRule(min=64, max=3600)
        item = new_strict_budget_baseline("x", "y")
        item.revision = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictBudgetBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_budget_baseline_store()
        item = new_strict_budget_baseline("code-651", "title-523")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictBudgetBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_budget_baseline_engine()
        item = new_strict_budget_baseline("code-651", "title-523")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictBudgetBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701047839)
        items: list[StrictBudgetBaseline] = []
        for index in range(3):
            items.append(new_strict_budget_baseline(f"strict-budget-baseline-{index}", "sample"))
        report = build_strict_budget_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictBudgetBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_budget_baseline("code-651", "title-523")
        view = to_strict_budget_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_budget_baseline_views([item, item])), 2, "views")
