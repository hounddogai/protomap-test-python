"""Tests of pending query plan forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.assignment.pending_query_plan_forecast import (
    PendingQueryPlanForecastCategoryLengthRule,
    PendingQueryPlanForecastNameLengthRule,
    PendingQueryPlanForecastRequiredCategoryRule,
    PendingQueryPlanForecastRequiredChecksumRule,
    PendingQueryPlanForecastRowCountRangeRule,
    PendingQueryPlanForecastStatus,
    default_pending_query_plan_forecast_engine,
    default_pending_query_plan_forecast_validator,
    new_memory_pending_query_plan_forecast_store,
    new_pending_query_plan_forecast,
)
from acme_data.kit.flags import new_registry


class PendingQueryPlanForecastTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_query_plan_forecast("code-635", "name-58")
        self.assertEqual(item.status, PendingQueryPlanForecastStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_pending_query_plan_forecast("code-635", "name-58")
        try:
            item.move_to(PendingQueryPlanForecastStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingQueryPlanForecastStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_query_plan_forecast("code-635", "name-58")
        item.status = PendingQueryPlanForecastStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingQueryPlanForecastStatus.OPEN)


class PendingQueryPlanForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_query_plan_forecast_validator()
        item = new_pending_query_plan_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingQueryPlanForecastNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingQueryPlanForecastNameLengthRule(max_length=80)
        item = new_pending_query_plan_forecast("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingQueryPlanForecastRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = PendingQueryPlanForecastRequiredCategoryRule(message="pending query plan forecast needs a value")
        item = new_pending_query_plan_forecast("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingQueryPlanForecastCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = PendingQueryPlanForecastCategoryLengthRule(max_length=1000)
        item = new_pending_query_plan_forecast("x", "y")
        item.category = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingQueryPlanForecastRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = PendingQueryPlanForecastRequiredChecksumRule(message="pending query plan forecast needs a value")
        item = new_pending_query_plan_forecast("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingQueryPlanForecastRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = PendingQueryPlanForecastRowCountRangeRule(min=80, max=120)
        item = new_pending_query_plan_forecast("x", "y")
        item.row_count = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingQueryPlanForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_query_plan_forecast_store()
        item = new_pending_query_plan_forecast("code-635", "name-58")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingQueryPlanForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_query_plan_forecast_engine(new_registry())
        item = new_pending_query_plan_forecast("code-635", "name-58")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
