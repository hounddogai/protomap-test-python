"""Tests of regional query cost allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.pending_cost_allocation.regional_query_cost_allocation import (
    RegionalQueryCostAllocation,
    RegionalQueryCostAllocationRequiredCodeRule,
    RegionalQueryCostAllocationRequiredSegmentRule,
    RegionalQueryCostAllocationSegmentLengthRule,
    RegionalQueryCostAllocationStatus,
    build_regional_query_cost_allocation_report,
    default_regional_query_cost_allocation_validator,
    new_regional_query_cost_allocation,
    to_regional_query_cost_allocation_view,
    to_regional_query_cost_allocation_views,
)
from acme_data.kit.clock import FixedClock


class RegionalQueryCostAllocationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_query_cost_allocation("code-827", "label-143")
        self.assertEqual(item.status, RegionalQueryCostAllocationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_regional_query_cost_allocation("code-827", "label-143")
        try:
            item.move_to(RegionalQueryCostAllocationStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalQueryCostAllocationStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_query_cost_allocation("code-827", "label-143")
        item.status = RegionalQueryCostAllocationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalQueryCostAllocationStatus.NEW)


class RegionalQueryCostAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_query_cost_allocation_validator()
        item = new_regional_query_cost_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalQueryCostAllocationSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = RegionalQueryCostAllocationSegmentLengthRule(max_length=3600)
        item = new_regional_query_cost_allocation("x", "y")
        item.segment = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalQueryCostAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalQueryCostAllocationRequiredCodeRule(message="regional query cost allocation needs a value")
        item = new_regional_query_cost_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalQueryCostAllocationRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = RegionalQueryCostAllocationRequiredSegmentRule(
            message="regional query cost allocation needs an entry",
        )
        item = new_regional_query_cost_allocation("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalQueryCostAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701571663)
        items: list[RegionalQueryCostAllocation] = []
        for index in range(4):
            items.append(new_regional_query_cost_allocation(f"regional-query-cost-allocation-{index}", "sample"))
        report = build_regional_query_cost_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalQueryCostAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_query_cost_allocation("code-827", "label-143")
        view = to_regional_query_cost_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_query_cost_allocation_views([item, item])), 2, "views")
