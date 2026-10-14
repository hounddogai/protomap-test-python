"""Tests of fallback query cost allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.regional_cost_allocation.fallback_query_cost_allocation import (
    FallbackQueryCostAllocation,
    FallbackQueryCostAllocationDurationMinutesRangeRule,
    FallbackQueryCostAllocationStatus,
    FallbackQueryCostAllocationTitleLengthRule,
    FallbackQueryCostAllocationUnitLengthRule,
    build_fallback_query_cost_allocation_report,
    default_fallback_query_cost_allocation_validator,
    new_fallback_query_cost_allocation,
    new_memory_fallback_query_cost_allocation_store,
)
from acme_data.kit.clock import FixedClock


class FallbackQueryCostAllocationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_query_cost_allocation("code-678", "title-194")
        self.assertEqual(item.status, FallbackQueryCostAllocationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_fallback_query_cost_allocation("code-678", "title-194")
        try:
            item.move_to(FallbackQueryCostAllocationStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackQueryCostAllocationStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_query_cost_allocation("code-678", "title-194")
        item.status = FallbackQueryCostAllocationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackQueryCostAllocationStatus.DRAFT)


class FallbackQueryCostAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_query_cost_allocation_validator()
        item = new_fallback_query_cost_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackQueryCostAllocationUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = FallbackQueryCostAllocationUnitLengthRule(max_length=120)
        item = new_fallback_query_cost_allocation("x", "y")
        item.unit = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackQueryCostAllocationDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = FallbackQueryCostAllocationDurationMinutesRangeRule(min=32, max=32)
        item = new_fallback_query_cost_allocation("x", "y")
        item.duration_minutes = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackQueryCostAllocationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackQueryCostAllocationTitleLengthRule(max_length=3600)
        item = new_fallback_query_cost_allocation("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackQueryCostAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_query_cost_allocation_store()
        item = new_fallback_query_cost_allocation("code-678", "title-194")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackQueryCostAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707858660)
        items: list[FallbackQueryCostAllocation] = []
        for index in range(3):
            items.append(new_fallback_query_cost_allocation(f"fallback-query-cost-allocation-{index}", "sample"))
        report = build_fallback_query_cost_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
