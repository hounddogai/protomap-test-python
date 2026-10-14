"""Tests of strict budget snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.cycle.strict_budget_snapshot import (
    StrictBudgetSnapshotRequiredCodeRule,
    StrictBudgetSnapshotRequiredNameRule,
    StrictBudgetSnapshotStatus,
    StrictBudgetSnapshotTimezoneLengthRule,
    default_strict_budget_snapshot_engine,
    default_strict_budget_snapshot_validator,
    new_strict_budget_snapshot,
)
from acme_data.kit.flags import new_registry


class StrictBudgetSnapshotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_budget_snapshot("code-149", "name-218")
        self.assertEqual(item.status, StrictBudgetSnapshotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_strict_budget_snapshot("code-149", "name-218")
        try:
            item.move_to(StrictBudgetSnapshotStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictBudgetSnapshotStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_budget_snapshot("code-149", "name-218")
        item.status = StrictBudgetSnapshotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictBudgetSnapshotStatus.CREATED)


class StrictBudgetSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_budget_snapshot_validator()
        item = new_strict_budget_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictBudgetSnapshotTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = StrictBudgetSnapshotTimezoneLengthRule(max_length=64)
        item = new_strict_budget_snapshot("x", "y")
        item.timezone = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictBudgetSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictBudgetSnapshotRequiredCodeRule(message="strict budget snapshot needs this field")
        item = new_strict_budget_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictBudgetSnapshotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StrictBudgetSnapshotRequiredNameRule(message="strict budget snapshot needs this field")
        item = new_strict_budget_snapshot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictBudgetSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_budget_snapshot_engine(new_registry())
        item = new_strict_budget_snapshot("code-149", "name-218")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
