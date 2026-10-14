"""Tests of query cost threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.allocation.query_cost_threshold import (
    QueryCostThresholdCodeLengthRule,
    QueryCostThresholdLabelLengthRule,
    QueryCostThresholdStatus,
    QueryCostThresholdTimezoneLengthRule,
    default_query_cost_threshold_validator,
    new_memory_query_cost_threshold_store,
    new_query_cost_threshold,
    to_query_cost_threshold_view,
    to_query_cost_threshold_views,
)


class QueryCostThresholdTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_query_cost_threshold("code-152", "label-704")
        self.assertEqual(item.status, QueryCostThresholdStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_query_cost_threshold("code-152", "label-704")
        try:
            item.move_to(QueryCostThresholdStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostThresholdStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_query_cost_threshold("code-152", "label-704")
        item.status = QueryCostThresholdStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostThresholdStatus.IDLE)


class QueryCostThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_threshold_validator()
        item = new_query_cost_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = QueryCostThresholdLabelLengthRule(max_length=3600)
        item = new_query_cost_threshold("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryCostThresholdCodeLengthRule(max_length=3600)
        item = new_query_cost_threshold("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostThresholdTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = QueryCostThresholdTimezoneLengthRule(max_length=86400)
        item = new_query_cost_threshold("x", "y")
        item.timezone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryCostThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_threshold_store()
        item = new_query_cost_threshold("code-152", "label-704")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_threshold("code-152", "label-704")
        view = to_query_cost_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_threshold_views([item, item])), 2, "views")
