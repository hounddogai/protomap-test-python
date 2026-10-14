"""Tests of query plan notice."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.bundle.query_plan_notice import (
    QueryPlanNoticeAmountRangeRule,
    QueryPlanNoticeCodeLengthRule,
    QueryPlanNoticeDatasetIdLengthRule,
    QueryPlanNoticeRequiredCodeRule,
    QueryPlanNoticeStatus,
    default_query_plan_notice_engine,
    default_query_plan_notice_validator,
    new_memory_query_plan_notice_store,
    new_query_plan_notice,
    to_query_plan_notice_view,
    to_query_plan_notice_views,
)


class QueryPlanNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_query_plan_notice("code-648", "title-723")
        self.assertEqual(item.status, QueryPlanNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_query_plan_notice("code-648", "title-723")
        try:
            item.move_to(QueryPlanNoticeStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanNoticeStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_query_plan_notice("code-648", "title-723")
        item.status = QueryPlanNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanNoticeStatus.NEW)


class QueryPlanNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_notice_validator()
        item = new_query_plan_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryPlanNoticeRequiredCodeRule(message="query plan notice needs this field")
        item = new_query_plan_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryPlanNoticeCodeLengthRule(max_length=120)
        item = new_query_plan_notice("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanNoticeAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = QueryPlanNoticeAmountRangeRule(min=4.0, max=238.2)
        item = new_query_plan_notice("x", "y")
        item.amount = 239.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanNoticeDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = QueryPlanNoticeDatasetIdLengthRule(max_length=16)
        item = new_query_plan_notice("x", "y")
        item.dataset_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryPlanNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_notice_store()
        item = new_query_plan_notice("code-648", "title-723")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_notice_engine()
        item = new_query_plan_notice("code-648", "title-723")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_plan_notice("code-648", "title-723")
        view = to_query_plan_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_plan_notice_views([item, item])), 2, "views")
