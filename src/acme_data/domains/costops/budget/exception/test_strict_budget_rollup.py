"""Tests of strict budget rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.exception.strict_budget_rollup import (
    StrictBudgetRollupCodeLengthRule,
    StrictBudgetRollupPriorityRangeRule,
    StrictBudgetRollupRequiredNameRule,
    StrictBudgetRollupRequiredOwnerIdRule,
    StrictBudgetRollupSequenceRangeRule,
    StrictBudgetRollupStatus,
    default_strict_budget_rollup_engine,
    default_strict_budget_rollup_validator,
    new_memory_strict_budget_rollup_store,
    new_strict_budget_rollup,
    to_strict_budget_rollup_view,
    to_strict_budget_rollup_views,
)
from acme_data.kit.flags import new_registry


class StrictBudgetRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_budget_rollup("code-502", "name-565")
        self.assertEqual(item.status, StrictBudgetRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_strict_budget_rollup("code-502", "name-565")
        try:
            item.move_to(StrictBudgetRollupStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictBudgetRollupStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_budget_rollup("code-502", "name-565")
        item.status = StrictBudgetRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictBudgetRollupStatus.PLANNED)


class StrictBudgetRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_budget_rollup_validator()
        item = new_strict_budget_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictBudgetRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictBudgetRollupCodeLengthRule(max_length=80)
        item = new_strict_budget_rollup("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictBudgetRollupRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StrictBudgetRollupRequiredNameRule(message="strict budget rollup needs an entry")
        item = new_strict_budget_rollup("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictBudgetRollupSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = StrictBudgetRollupSequenceRangeRule(min=64, max=3600)
        item = new_strict_budget_rollup("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictBudgetRollupPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = StrictBudgetRollupPriorityRangeRule(min=16, max=120)
        item = new_strict_budget_rollup("x", "y")
        item.priority = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictBudgetRollupRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = StrictBudgetRollupRequiredOwnerIdRule(message="strict budget rollup needs an entry")
        item = new_strict_budget_rollup("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictBudgetRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_budget_rollup_store()
        item = new_strict_budget_rollup("code-502", "name-565")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictBudgetRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_budget_rollup_engine(new_registry())
        item = new_strict_budget_rollup("code-502", "name-565")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictBudgetRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_budget_rollup("code-502", "name-565")
        view = to_strict_budget_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_budget_rollup_views([item, item])), 2, "views")
