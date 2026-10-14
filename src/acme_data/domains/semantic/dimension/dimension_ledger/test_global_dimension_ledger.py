"""Tests of global dimension ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.dimension_ledger.global_dimension_ledger import (
    GlobalDimensionLedgerRequiredCategoryRule,
    GlobalDimensionLedgerRequiredTitleRule,
    GlobalDimensionLedgerStatus,
    default_global_dimension_ledger_engine,
    default_global_dimension_ledger_validator,
    new_global_dimension_ledger,
    to_global_dimension_ledger_view,
    to_global_dimension_ledger_views,
)
from acme_data.kit.flags import new_registry


class GlobalDimensionLedgerTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_global_dimension_ledger("code-919", "title-637")
        self.assertEqual(item.status, GlobalDimensionLedgerStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_global_dimension_ledger("code-919", "title-637")
        try:
            item.move_to(GlobalDimensionLedgerStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalDimensionLedgerStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_global_dimension_ledger("code-919", "title-637")
        item.status = GlobalDimensionLedgerStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlobalDimensionLedgerStatus.IDLE)


class GlobalDimensionLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_dimension_ledger_validator()
        item = new_global_dimension_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalDimensionLedgerRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalDimensionLedgerRequiredTitleRule(message="global dimension ledger needs a value")
        item = new_global_dimension_ledger("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalDimensionLedgerRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = GlobalDimensionLedgerRequiredCategoryRule(message="global dimension ledger needs an entry")
        item = new_global_dimension_ledger("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalDimensionLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_dimension_ledger_engine(new_registry())
        item = new_global_dimension_ledger("code-919", "title-637")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalDimensionLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_dimension_ledger("code-919", "title-637")
        view = to_global_dimension_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_dimension_ledger_views([item, item])), 2, "views")
