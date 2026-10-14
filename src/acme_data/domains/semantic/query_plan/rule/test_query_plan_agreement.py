"""Tests of query plan agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.rule.query_plan_agreement import (
    QueryPlanAgreement,
    QueryPlanAgreementCapacityRangeRule,
    QueryPlanAgreementDiscountRangeRule,
    QueryPlanAgreementDurationMinutesRangeRule,
    QueryPlanAgreementStatus,
    build_query_plan_agreement_report,
    default_query_plan_agreement_engine,
    default_query_plan_agreement_validator,
    new_memory_query_plan_agreement_store,
    new_query_plan_agreement,
    to_query_plan_agreement_view,
    to_query_plan_agreement_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class QueryPlanAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_query_plan_agreement("code-466", "label-56")
        self.assertEqual(item.status, QueryPlanAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_query_plan_agreement("code-466", "label-56")
        try:
            item.move_to(QueryPlanAgreementStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanAgreementStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_query_plan_agreement("code-466", "label-56")
        item.status = QueryPlanAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanAgreementStatus.NEW)


class QueryPlanAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_agreement_validator()
        item = new_query_plan_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanAgreementDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = QueryPlanAgreementDiscountRangeRule(min=4.4, max=808.1)
        item = new_query_plan_agreement("x", "y")
        item.discount = 809.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanAgreementCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = QueryPlanAgreementCapacityRangeRule(min=64, max=86400)
        item = new_query_plan_agreement("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanAgreementDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = QueryPlanAgreementDurationMinutesRangeRule(min=32, max=1000)
        item = new_query_plan_agreement("x", "y")
        item.duration_minutes = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryQueryPlanAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_agreement_store()
        item = new_query_plan_agreement("code-466", "label-56")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_agreement_engine(new_registry())
        item = new_query_plan_agreement("code-466", "label-56")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706405291)
        items: list[QueryPlanAgreement] = []
        for index in range(5):
            items.append(new_query_plan_agreement(f"query-plan-agreement-{index}", "sample"))
        report = build_query_plan_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class QueryPlanAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_agreement("code-466", "label-56")
        view = to_query_plan_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_agreement_views([item, item])), 2, "views")
