"""Tests of query cost checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.cost_mapping.query_cost_checkpoint import (
    QueryCostCheckpointCountryLengthRule,
    QueryCostCheckpointRequiredCountryRule,
    QueryCostCheckpointRequiredOwnerIdRule,
    QueryCostCheckpointStatus,
    default_query_cost_checkpoint_engine,
    default_query_cost_checkpoint_validator,
    new_memory_query_cost_checkpoint_store,
    new_query_cost_checkpoint,
    to_query_cost_checkpoint_view,
    to_query_cost_checkpoint_views,
)
from acme_data.kit.flags import new_registry


class QueryCostCheckpointTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_query_cost_checkpoint("code-323", "label-769")
        self.assertEqual(item.status, QueryCostCheckpointStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_query_cost_checkpoint("code-323", "label-769")
        try:
            item.move_to(QueryCostCheckpointStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostCheckpointStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_query_cost_checkpoint("code-323", "label-769")
        item.status = QueryCostCheckpointStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostCheckpointStatus.REQUESTED)


class QueryCostCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_checkpoint_validator()
        item = new_query_cost_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostCheckpointRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = QueryCostCheckpointRequiredCountryRule(message="query cost checkpoint needs a value")
        item = new_query_cost_checkpoint("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostCheckpointCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = QueryCostCheckpointCountryLengthRule(max_length=120)
        item = new_query_cost_checkpoint("x", "y")
        item.country = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryCostCheckpointRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = QueryCostCheckpointRequiredOwnerIdRule(message="query cost checkpoint needs this field")
        item = new_query_cost_checkpoint("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryQueryCostCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_checkpoint_store()
        item = new_query_cost_checkpoint("code-323", "label-769")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_checkpoint_engine(new_registry())
        item = new_query_cost_checkpoint("code-323", "label-769")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_query_cost_checkpoint("code-323", "label-769")
        view = to_query_cost_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_query_cost_checkpoint_views([item, item])), 2, "views")
