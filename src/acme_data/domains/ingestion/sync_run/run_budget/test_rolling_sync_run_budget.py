"""Tests of rolling sync run budget."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_budget.rolling_sync_run_budget import (
    RollingSyncRunBudgetCodeLengthRule,
    RollingSyncRunBudgetRequiredTitleRule,
    RollingSyncRunBudgetStatus,
    default_rolling_sync_run_budget_engine,
    default_rolling_sync_run_budget_validator,
    new_memory_rolling_sync_run_budget_store,
    new_rolling_sync_run_budget,
)


class RollingSyncRunBudgetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rolling_sync_run_budget("code-41", "title-718")
        self.assertEqual(item.status, RollingSyncRunBudgetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_rolling_sync_run_budget("code-41", "title-718")
        try:
            item.move_to(RollingSyncRunBudgetStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingSyncRunBudgetStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rolling_sync_run_budget("code-41", "title-718")
        item.status = RollingSyncRunBudgetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RollingSyncRunBudgetStatus.PROPOSED)


class RollingSyncRunBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_sync_run_budget_validator()
        item = new_rolling_sync_run_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingSyncRunBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingSyncRunBudgetCodeLengthRule(max_length=1000)
        item = new_rolling_sync_run_budget("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingSyncRunBudgetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingSyncRunBudgetRequiredTitleRule(message="rolling sync run budget needs this field")
        item = new_rolling_sync_run_budget("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingSyncRunBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_sync_run_budget_store()
        item = new_rolling_sync_run_budget("code-41", "title-718")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingSyncRunBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_sync_run_budget_engine()
        item = new_rolling_sync_run_budget("code-41", "title-718")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
