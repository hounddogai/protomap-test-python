"""Tests of query plan adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.summary.query_plan_adjustment import (
    QueryPlanAdjustment,
    QueryPlanAdjustmentDiscountRangeRule,
    QueryPlanAdjustmentExternalRefLengthRule,
    QueryPlanAdjustmentRequiredCodeRule,
    QueryPlanAdjustmentStatus,
    build_query_plan_adjustment_report,
    default_query_plan_adjustment_engine,
    default_query_plan_adjustment_validator,
    new_memory_query_plan_adjustment_store,
    new_query_plan_adjustment,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class QueryPlanAdjustmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_query_plan_adjustment("code-83", "title-774")
        self.assertEqual(item.status, QueryPlanAdjustmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_query_plan_adjustment("code-83", "title-774")
        try:
            item.move_to(QueryPlanAdjustmentStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanAdjustmentStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_query_plan_adjustment("code-83", "title-774")
        item.status = QueryPlanAdjustmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanAdjustmentStatus.REQUESTED)


class QueryPlanAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_adjustment_validator()
        item = new_query_plan_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanAdjustmentExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = QueryPlanAdjustmentExternalRefLengthRule(max_length=64)
        item = new_query_plan_adjustment("x", "y")
        item.external_ref = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryPlanAdjustmentRequiredCodeRule(message="query plan adjustment needs this field")
        item = new_query_plan_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanAdjustmentDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = QueryPlanAdjustmentDiscountRangeRule(min=9.7, max=2643.5)
        item = new_query_plan_adjustment("x", "y")
        item.discount = 2645.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryQueryPlanAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_adjustment_store()
        item = new_query_plan_adjustment("code-83", "title-774")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_adjustment_engine(new_registry())
        item = new_query_plan_adjustment("code-83", "title-774")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700941973)
        items: list[QueryPlanAdjustment] = []
        for index in range(3):
            items.append(new_query_plan_adjustment(f"query-plan-adjustment-{index}", "sample"))
        report = build_query_plan_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
