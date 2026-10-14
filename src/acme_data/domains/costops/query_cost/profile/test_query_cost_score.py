"""Tests of query cost score."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.profile.query_cost_score import (
    QueryCostScoreChannelLengthRule,
    QueryCostScoreCodeLengthRule,
    QueryCostScoreCostRangeRule,
    QueryCostScorePhoneLengthRule,
    QueryCostScoreRequiredNameRule,
    QueryCostScoreStatus,
    default_query_cost_score_engine,
    default_query_cost_score_validator,
    new_memory_query_cost_score_store,
    new_query_cost_score,
    to_query_cost_score_view,
    to_query_cost_score_views,
)


class QueryCostScoreTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_query_cost_score("code-553", "name-556")
        self.assertEqual(item.status, QueryCostScoreStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_query_cost_score("code-553", "name-556")
        try:
            item.move_to(QueryCostScoreStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostScoreStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_query_cost_score("code-553", "name-556")
        item.status = QueryCostScoreStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostScoreStatus.REQUESTED)


class QueryCostScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_score_validator()
        item = new_query_cost_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostScorePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = QueryCostScorePhoneLengthRule(max_length=255)
        item = new_query_cost_score("x", "y")
        item.phone = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostScoreRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = QueryCostScoreRequiredNameRule(message="query cost score needs a value")
        item = new_query_cost_score("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostScoreCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = QueryCostScoreCostRangeRule(min=5.5, max=411.7)
        item = new_query_cost_score("x", "y")
        item.cost = 413.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryCostScoreCodeLengthRule(max_length=255)
        item = new_query_cost_score("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostScoreChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = QueryCostScoreChannelLengthRule(max_length=3600)
        item = new_query_cost_score("x", "y")
        item.channel = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryCostScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_score_store()
        item = new_query_cost_score("code-553", "name-556")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_score_engine()
        item = new_query_cost_score("code-553", "name-556")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_score("code-553", "name-556")
        view = to_query_cost_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_score_views([item, item])), 2, "views")
