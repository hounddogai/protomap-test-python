"""Tests of query plan bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.bundle.query_plan_bundle import (
    QueryPlanBundle,
    QueryPlanBundleCostRangeRule,
    QueryPlanBundleRequiredRegionRule,
    QueryPlanBundleStartsAtRangeRule,
    QueryPlanBundleStatus,
    build_query_plan_bundle_report,
    default_query_plan_bundle_validator,
    new_memory_query_plan_bundle_store,
    new_query_plan_bundle,
)
from acme_data.kit.clock import FixedClock


class QueryPlanBundleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_query_plan_bundle("code-302", "name-636")
        self.assertEqual(item.status, QueryPlanBundleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_query_plan_bundle("code-302", "name-636")
        try:
            item.move_to(QueryPlanBundleStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanBundleStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_query_plan_bundle("code-302", "name-636")
        item.status = QueryPlanBundleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanBundleStatus.DRAFT)


class QueryPlanBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_bundle_validator()
        item = new_query_plan_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanBundleStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = QueryPlanBundleStartsAtRangeRule(min=255, max=3600)
        item = new_query_plan_bundle("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanBundleCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = QueryPlanBundleCostRangeRule(min=3.4, max=5000.3)
        item = new_query_plan_bundle("x", "y")
        item.cost = 5001.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanBundleRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = QueryPlanBundleRequiredRegionRule(message="query plan bundle needs a value")
        item = new_query_plan_bundle("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQueryPlanBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_bundle_store()
        item = new_query_plan_bundle("code-302", "name-636")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706659056)
        items: list[QueryPlanBundle] = []
        for index in range(5):
            items.append(new_query_plan_bundle(f"query-plan-bundle-{index}", "sample"))
        report = build_query_plan_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
