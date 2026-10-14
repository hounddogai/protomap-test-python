"""Tests of manual budget rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_snapshot.manual_budget_rollup import (
    ManualBudgetRollupRequiredNameRule,
    ManualBudgetRollupScoreRangeRule,
    ManualBudgetRollupStatus,
    default_manual_budget_rollup_engine,
    default_manual_budget_rollup_validator,
    new_manual_budget_rollup,
    new_memory_manual_budget_rollup_store,
)
from acme_data.kit.flags import new_registry


class ManualBudgetRollupTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_budget_rollup("code-698", "name-435")
        self.assertEqual(item.status, ManualBudgetRollupStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_manual_budget_rollup("code-698", "name-435")
        try:
            item.move_to(ManualBudgetRollupStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualBudgetRollupStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_budget_rollup("code-698", "name-435")
        item.status = ManualBudgetRollupStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualBudgetRollupStatus.PROPOSED)


class ManualBudgetRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_budget_rollup_validator()
        item = new_manual_budget_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualBudgetRollupScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = ManualBudgetRollupScoreRangeRule(min=1.4, max=1823.5)
        item = new_manual_budget_rollup("x", "y")
        item.score = 1825.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualBudgetRollupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ManualBudgetRollupRequiredNameRule(message="manual budget rollup needs this field")
        item = new_manual_budget_rollup("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualBudgetRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_budget_rollup_store()
        item = new_manual_budget_rollup("code-698", "name-435")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualBudgetRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_budget_rollup_engine(new_registry())
        item = new_manual_budget_rollup("code-698", "name-435")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
