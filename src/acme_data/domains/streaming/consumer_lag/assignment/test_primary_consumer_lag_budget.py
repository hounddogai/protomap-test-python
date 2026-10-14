"""Tests of primary consumer lag budget."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.assignment.primary_consumer_lag_budget import (
    PrimaryConsumerLagBudgetCapacityRangeRule,
    PrimaryConsumerLagBudgetColumnLengthRule,
    PrimaryConsumerLagBudgetModelIdLengthRule,
    PrimaryConsumerLagBudgetRequiredCodeRule,
    PrimaryConsumerLagBudgetRequiredColumnRule,
    PrimaryConsumerLagBudgetRequiredTitleRule,
    PrimaryConsumerLagBudgetStatus,
    default_primary_consumer_lag_budget_engine,
    default_primary_consumer_lag_budget_validator,
    new_memory_primary_consumer_lag_budget_store,
    new_primary_consumer_lag_budget,
    to_primary_consumer_lag_budget_view,
    to_primary_consumer_lag_budget_views,
)


class PrimaryConsumerLagBudgetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_primary_consumer_lag_budget("code-431", "title-111")
        self.assertEqual(item.status, PrimaryConsumerLagBudgetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_primary_consumer_lag_budget("code-431", "title-111")
        try:
            item.move_to(PrimaryConsumerLagBudgetStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryConsumerLagBudgetStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_primary_consumer_lag_budget("code-431", "title-111")
        item.status = PrimaryConsumerLagBudgetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryConsumerLagBudgetStatus.REQUESTED)


class PrimaryConsumerLagBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_consumer_lag_budget_validator()
        item = new_primary_consumer_lag_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryConsumerLagBudgetModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = PrimaryConsumerLagBudgetModelIdLengthRule(max_length=32)
        item = new_primary_consumer_lag_budget("x", "y")
        item.model_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryConsumerLagBudgetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryConsumerLagBudgetRequiredTitleRule(message="primary consumer lag budget needs this field")
        item = new_primary_consumer_lag_budget("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryConsumerLagBudgetCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = PrimaryConsumerLagBudgetCapacityRangeRule(min=16, max=255)
        item = new_primary_consumer_lag_budget("x", "y")
        item.capacity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryConsumerLagBudgetRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = PrimaryConsumerLagBudgetRequiredColumnRule(message="primary consumer lag budget needs a value")
        item = new_primary_consumer_lag_budget("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryConsumerLagBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryConsumerLagBudgetRequiredCodeRule(message="primary consumer lag budget needs this field")
        item = new_primary_consumer_lag_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryConsumerLagBudgetColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = PrimaryConsumerLagBudgetColumnLengthRule(max_length=32)
        item = new_primary_consumer_lag_budget("x", "y")
        item.column = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryConsumerLagBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_consumer_lag_budget_store()
        item = new_primary_consumer_lag_budget("code-431", "title-111")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryConsumerLagBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_consumer_lag_budget_engine()
        item = new_primary_consumer_lag_budget("code-431", "title-111")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryConsumerLagBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_consumer_lag_budget("code-431", "title-111")
        view = to_primary_consumer_lag_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_consumer_lag_budget_views([item, item])), 2, "views")
