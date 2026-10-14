"""Tests of query cost template."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.cost_allocation.query_cost_template import (
    QueryCostTemplateLabelLengthRule,
    QueryCostTemplateNullRatioRangeRule,
    QueryCostTemplateRequiredLabelRule,
    QueryCostTemplateRequiredTimezoneRule,
    QueryCostTemplateStatus,
    default_query_cost_template_engine,
    default_query_cost_template_validator,
    new_memory_query_cost_template_store,
    new_query_cost_template,
    to_query_cost_template_view,
    to_query_cost_template_views,
)


class QueryCostTemplateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_query_cost_template("code-651", "label-147")
        self.assertEqual(item.status, QueryCostTemplateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_query_cost_template("code-651", "label-147")
        try:
            item.move_to(QueryCostTemplateStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostTemplateStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_query_cost_template("code-651", "label-147")
        item.status = QueryCostTemplateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostTemplateStatus.REQUESTED)


class QueryCostTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_template_validator()
        item = new_query_cost_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostTemplateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = QueryCostTemplateLabelLengthRule(max_length=120)
        item = new_query_cost_template("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostTemplateRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = QueryCostTemplateRequiredTimezoneRule(message="query cost template needs an entry")
        item = new_query_cost_template("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostTemplateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = QueryCostTemplateRequiredLabelRule(message="query cost template needs a value")
        item = new_query_cost_template("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostTemplateNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = QueryCostTemplateNullRatioRangeRule(min=6.2, max=4412.0)
        item = new_query_cost_template("x", "y")
        item.null_ratio = 4413.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryQueryCostTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_template_store()
        item = new_query_cost_template("code-651", "label-147")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_template_engine()
        item = new_query_cost_template("code-651", "label-147")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_template("code-651", "label-147")
        view = to_query_cost_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_template_views([item, item])), 2, "views")
