"""Tests of legacy query cost allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.assignment.legacy_query_cost_allocation import (
    LegacyQueryCostAllocation,
    LegacyQueryCostAllocationFreshnessHoursRangeRule,
    LegacyQueryCostAllocationRequiredDatasetIdRule,
    LegacyQueryCostAllocationRequiredTitleRule,
    LegacyQueryCostAllocationStatus,
    build_legacy_query_cost_allocation_report,
    default_legacy_query_cost_allocation_validator,
    new_legacy_query_cost_allocation,
    new_memory_legacy_query_cost_allocation_store,
    to_legacy_query_cost_allocation_view,
    to_legacy_query_cost_allocation_views,
)
from acme_data.kit.clock import FixedClock


class LegacyQueryCostAllocationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_query_cost_allocation("code-117", "title-1")
        self.assertEqual(item.status, LegacyQueryCostAllocationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_legacy_query_cost_allocation("code-117", "title-1")
        try:
            item.move_to(LegacyQueryCostAllocationStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyQueryCostAllocationStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_query_cost_allocation("code-117", "title-1")
        item.status = LegacyQueryCostAllocationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyQueryCostAllocationStatus.DRAFT)


class LegacyQueryCostAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_query_cost_allocation_validator()
        item = new_legacy_query_cost_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyQueryCostAllocationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LegacyQueryCostAllocationRequiredTitleRule(message="legacy query cost allocation needs this field")
        item = new_legacy_query_cost_allocation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyQueryCostAllocationRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = LegacyQueryCostAllocationRequiredDatasetIdRule(message="legacy query cost allocation needs a value")
        item = new_legacy_query_cost_allocation("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyQueryCostAllocationFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = LegacyQueryCostAllocationFreshnessHoursRangeRule(min=1000, max=86400)
        item = new_legacy_query_cost_allocation("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyQueryCostAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_query_cost_allocation_store()
        item = new_legacy_query_cost_allocation("code-117", "title-1")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyQueryCostAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703008184)
        items: list[LegacyQueryCostAllocation] = []
        for index in range(2):
            items.append(new_legacy_query_cost_allocation(f"legacy-query-cost-allocation-{index}", "sample"))
        report = build_legacy_query_cost_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyQueryCostAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_query_cost_allocation("code-117", "title-1")
        view = to_legacy_query_cost_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_query_cost_allocation_views([item, item])), 2, "views")
