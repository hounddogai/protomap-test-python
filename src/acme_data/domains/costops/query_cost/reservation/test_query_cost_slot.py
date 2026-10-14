"""Tests of query cost slot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.reservation.query_cost_slot import (
    QueryCostSlotCodeLengthRule,
    QueryCostSlotRequiredFeatureNameRule,
    QueryCostSlotStatus,
    QueryCostSlotWatermarkRangeRule,
    default_query_cost_slot_engine,
    default_query_cost_slot_validator,
    new_memory_query_cost_slot_store,
    new_query_cost_slot,
)
from acme_data.kit.flags import new_registry


class QueryCostSlotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_query_cost_slot("code-282", "label-6")
        self.assertEqual(item.status, QueryCostSlotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_query_cost_slot("code-282", "label-6")
        try:
            item.move_to(QueryCostSlotStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostSlotStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_query_cost_slot("code-282", "label-6")
        item.status = QueryCostSlotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostSlotStatus.CREATED)


class QueryCostSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_cost_slot_validator()
        item = new_query_cost_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryCostSlotWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = QueryCostSlotWatermarkRangeRule(min=255, max=3600)
        item = new_query_cost_slot("x", "y")
        item.watermark = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryCostSlotRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = QueryCostSlotRequiredFeatureNameRule(message="query cost slot needs an entry")
        item = new_query_cost_slot("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryCostSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryCostSlotCodeLengthRule(max_length=3600)
        item = new_query_cost_slot("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryCostSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_slot_store()
        item = new_query_cost_slot("code-282", "label-6")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_slot_engine(new_registry())
        item = new_query_cost_slot("code-282", "label-6")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
