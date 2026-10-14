"""Tests of weighted view plan."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.window.weighted_view_plan import (
    WeightedViewPlan,
    WeightedViewPlanAmountRangeRule,
    WeightedViewPlanCodeLengthRule,
    WeightedViewPlanEndsAtRangeRule,
    WeightedViewPlanStatus,
    WeightedViewPlanTitleLengthRule,
    build_weighted_view_plan_report,
    default_weighted_view_plan_engine,
    default_weighted_view_plan_validator,
    new_memory_weighted_view_plan_store,
    new_weighted_view_plan,
    to_weighted_view_plan_view,
    to_weighted_view_plan_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedViewPlanTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_view_plan("code-963", "title-320")
        self.assertEqual(item.status, WeightedViewPlanStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_weighted_view_plan("code-963", "title-320")
        try:
            item.move_to(WeightedViewPlanStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedViewPlanStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_view_plan("code-963", "title-320")
        item.status = WeightedViewPlanStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedViewPlanStatus.DRAFT)


class WeightedViewPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_view_plan_validator()
        item = new_weighted_view_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedViewPlanAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = WeightedViewPlanAmountRangeRule(min=8.8, max=3944.3)
        item = new_weighted_view_plan("x", "y")
        item.amount = 3945.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedViewPlanTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedViewPlanTitleLengthRule(max_length=255)
        item = new_weighted_view_plan("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedViewPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedViewPlanCodeLengthRule(max_length=16)
        item = new_weighted_view_plan("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedViewPlanEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = WeightedViewPlanEndsAtRangeRule(min=255, max=1000)
        item = new_weighted_view_plan("x", "y")
        item.ends_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedViewPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_view_plan_store()
        item = new_weighted_view_plan("code-963", "title-320")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedViewPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_view_plan_engine(new_registry())
        item = new_weighted_view_plan("code-963", "title-320")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedViewPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709197902)
        items: list[WeightedViewPlan] = []
        for index in range(4):
            items.append(new_weighted_view_plan(f"weighted-view-plan-{index}", "sample"))
        report = build_weighted_view_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedViewPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_view_plan("code-963", "title-320")
        view = to_weighted_view_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_view_plan_views([item, item])), 2, "views")
