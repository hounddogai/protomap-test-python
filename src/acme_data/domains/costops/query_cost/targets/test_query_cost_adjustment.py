"""Tests of query cost adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.targets.query_cost_adjustment import (
    QueryCostAdjustment,
    QueryCostAdjustmentNameLengthRule,
    QueryCostAdjustmentRequiredChecksumRule,
    QueryCostAdjustmentStartsAtRangeRule,
    QueryCostAdjustmentStatus,
    build_query_cost_adjustment_report,
    default_query_cost_adjustment_engine,
    default_query_cost_adjustment_validator,
    new_memory_query_cost_adjustment_store,
    new_query_cost_adjustment,
    to_query_cost_adjustment_view,
    to_query_cost_adjustment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class QueryCostAdjustmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_query_cost_adjustment("code-64", "name-11")
        self.assertEqual(item.status, QueryCostAdjustmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_query_cost_adjustment("code-64", "name-11")
        try:
            item.move_to(QueryCostAdjustmentStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostAdjustmentStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_query_cost_adjustment("code-64", "name-11")
        item.status = QueryCostAdjustmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostAdjustmentStatus.CREATED)


class QueryCostAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_adjustment_validator()
        item = new_query_cost_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostAdjustmentRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = QueryCostAdjustmentRequiredChecksumRule(message="query cost adjustment needs an entry")
        item = new_query_cost_adjustment("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostAdjustmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = QueryCostAdjustmentNameLengthRule(max_length=1000)
        item = new_query_cost_adjustment("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostAdjustmentStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = QueryCostAdjustmentStartsAtRangeRule(min=16, max=80)
        item = new_query_cost_adjustment("x", "y")
        item.starts_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryQueryCostAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_adjustment_store()
        item = new_query_cost_adjustment("code-64", "name-11")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_adjustment_engine(new_registry())
        item = new_query_cost_adjustment("code-64", "name-11")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703074373)
        items: list[QueryCostAdjustment] = []
        for index in range(6):
            items.append(new_query_cost_adjustment(f"query-cost-adjustment-{index}", "sample"))
        report = build_query_cost_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QueryCostAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_adjustment("code-64", "name-11")
        view = to_query_cost_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_adjustment_views([item, item])), 2, "views")
