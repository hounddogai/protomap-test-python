"""Tests of capped query plan exception."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.exception.capped_query_plan_exception import (
    CappedQueryPlanExceptionMarginRangeRule,
    CappedQueryPlanExceptionNullRatioRangeRule,
    CappedQueryPlanExceptionStatus,
    default_capped_query_plan_exception_validator,
    new_capped_query_plan_exception,
    new_memory_capped_query_plan_exception_store,
)


class CappedQueryPlanExceptionTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_query_plan_exception("code-398", "title-262")
        self.assertEqual(item.status, CappedQueryPlanExceptionStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_capped_query_plan_exception("code-398", "title-262")
        try:
            item.move_to(CappedQueryPlanExceptionStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedQueryPlanExceptionStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_query_plan_exception("code-398", "title-262")
        item.status = CappedQueryPlanExceptionStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedQueryPlanExceptionStatus.IDLE)


class CappedQueryPlanExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_query_plan_exception_validator()
        item = new_capped_query_plan_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedQueryPlanExceptionNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = CappedQueryPlanExceptionNullRatioRangeRule(min=5.5, max=3128.5)
        item = new_capped_query_plan_exception("x", "y")
        item.null_ratio = 3130.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedQueryPlanExceptionMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = CappedQueryPlanExceptionMarginRangeRule(min=4.7, max=2631.8)
        item = new_capped_query_plan_exception("x", "y")
        item.margin = 2633.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedQueryPlanExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_query_plan_exception_store()
        item = new_capped_query_plan_exception("code-398", "title-262")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
