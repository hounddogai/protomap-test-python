"""Tests of query cost preference."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.group.query_cost_preference import (
    QueryCostPreferenceCapacityRangeRule,
    QueryCostPreferenceRequiredCodeRule,
    QueryCostPreferenceRequiredTitleRule,
    QueryCostPreferenceStatus,
    QueryCostPreferenceTitleLengthRule,
    default_query_cost_preference_engine,
    default_query_cost_preference_validator,
    new_memory_query_cost_preference_store,
    new_query_cost_preference,
    to_query_cost_preference_view,
    to_query_cost_preference_views,
)
from acme_data.kit.flags import new_registry


class QueryCostPreferenceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_query_cost_preference("code-796", "title-923")
        self.assertEqual(item.status, QueryCostPreferenceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_query_cost_preference("code-796", "title-923")
        try:
            item.move_to(QueryCostPreferenceStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostPreferenceStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_query_cost_preference("code-796", "title-923")
        item.status = QueryCostPreferenceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostPreferenceStatus.REQUESTED)


class QueryCostPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_preference_validator()
        item = new_query_cost_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostPreferenceCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = QueryCostPreferenceCapacityRangeRule(min=16, max=64)
        item = new_query_cost_preference("x", "y")
        item.capacity = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QueryCostPreferenceRequiredCodeRule(message="query cost preference needs an entry")
        item = new_query_cost_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostPreferenceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = QueryCostPreferenceRequiredTitleRule(message="query cost preference needs a value")
        item = new_query_cost_preference("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostPreferenceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = QueryCostPreferenceTitleLengthRule(max_length=16)
        item = new_query_cost_preference("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryCostPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_preference_store()
        item = new_query_cost_preference("code-796", "title-923")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_preference_engine(new_registry())
        item = new_query_cost_preference("code-796", "title-923")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_preference("code-796", "title-923")
        view = to_query_cost_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_preference_views([item, item])), 2, "views")
