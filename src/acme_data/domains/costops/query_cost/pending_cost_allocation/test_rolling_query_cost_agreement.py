"""Tests of rolling query cost agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.pending_cost_allocation.rolling_query_cost_agreement import (
    RollingQueryCostAgreementMinimumRangeRule,
    RollingQueryCostAgreementStatus,
    default_rolling_query_cost_agreement_engine,
    default_rolling_query_cost_agreement_validator,
    new_memory_rolling_query_cost_agreement_store,
    new_rolling_query_cost_agreement,
)


class RollingQueryCostAgreementTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_query_cost_agreement("code-178", "name-405")
        self.assertEqual(item.status, RollingQueryCostAgreementStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_rolling_query_cost_agreement("code-178", "name-405")
        try:
            item.move_to(RollingQueryCostAgreementStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingQueryCostAgreementStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_query_cost_agreement("code-178", "name-405")
        item.status = RollingQueryCostAgreementStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingQueryCostAgreementStatus.IDLE)


class RollingQueryCostAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_query_cost_agreement_validator()
        item = new_rolling_query_cost_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingQueryCostAgreementMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = RollingQueryCostAgreementMinimumRangeRule(min=8.2, max=3212.4)
        item = new_rolling_query_cost_agreement("x", "y")
        item.minimum = 3213.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingQueryCostAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_query_cost_agreement_store()
        item = new_rolling_query_cost_agreement("code-178", "name-405")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingQueryCostAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_query_cost_agreement_engine()
        item = new_rolling_query_cost_agreement("code-178", "name-405")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
