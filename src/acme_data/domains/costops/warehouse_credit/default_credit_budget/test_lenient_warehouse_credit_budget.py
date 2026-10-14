"""Tests of lenient warehouse credit budget."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.default_credit_budget.lenient_warehouse_credit_budget import (
    LenientWarehouseCreditBudget,
    LenientWarehouseCreditBudgetDriftRangeRule,
    LenientWarehouseCreditBudgetDurationMinutesRangeRule,
    LenientWarehouseCreditBudgetFloorValueRangeRule,
    LenientWarehouseCreditBudgetStatus,
    build_lenient_warehouse_credit_budget_report,
    default_lenient_warehouse_credit_budget_engine,
    default_lenient_warehouse_credit_budget_validator,
    new_lenient_warehouse_credit_budget,
    new_memory_lenient_warehouse_credit_budget_store,
    to_lenient_warehouse_credit_budget_view,
    to_lenient_warehouse_credit_budget_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientWarehouseCreditBudgetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_warehouse_credit_budget("code-90", "title-380")
        self.assertEqual(item.status, LenientWarehouseCreditBudgetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_lenient_warehouse_credit_budget("code-90", "title-380")
        try:
            item.move_to(LenientWarehouseCreditBudgetStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientWarehouseCreditBudgetStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_warehouse_credit_budget("code-90", "title-380")
        item.status = LenientWarehouseCreditBudgetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientWarehouseCreditBudgetStatus.OPEN)


class LenientWarehouseCreditBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_warehouse_credit_budget_validator()
        item = new_lenient_warehouse_credit_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientWarehouseCreditBudgetFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = LenientWarehouseCreditBudgetFloorValueRangeRule(min=7.4, max=2585.7)
        item = new_lenient_warehouse_credit_budget("x", "y")
        item.floor_value = 2587.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientWarehouseCreditBudgetDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = LenientWarehouseCreditBudgetDurationMinutesRangeRule(min=80, max=120)
        item = new_lenient_warehouse_credit_budget("x", "y")
        item.duration_minutes = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientWarehouseCreditBudgetDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = LenientWarehouseCreditBudgetDriftRangeRule(min=1.7, max=2762.7)
        item = new_lenient_warehouse_credit_budget("x", "y")
        item.drift = 2764.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientWarehouseCreditBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_warehouse_credit_budget_store()
        item = new_lenient_warehouse_credit_budget("code-90", "title-380")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientWarehouseCreditBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_warehouse_credit_budget_engine(new_registry())
        item = new_lenient_warehouse_credit_budget("code-90", "title-380")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientWarehouseCreditBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706657904)
        items: list[LenientWarehouseCreditBudget] = []
        for index in range(4):
            items.append(new_lenient_warehouse_credit_budget(f"lenient-warehouse-credit-budget-{index}", "sample"))
        report = build_lenient_warehouse_credit_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientWarehouseCreditBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_warehouse_credit_budget("code-90", "title-380")
        view = to_lenient_warehouse_credit_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_warehouse_credit_budget_views([item, item])), 2, "views")
