"""Tests of default parameter budget."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.exception.default_parameter_budget import (
    DefaultParameterBudgetStatus,
    default_default_parameter_budget_engine,
    new_default_parameter_budget,
    new_memory_default_parameter_budget_store,
)
from acme_data.kit.flags import new_registry


class DefaultParameterBudgetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_parameter_budget("code-289", "name-37")
        self.assertEqual(item.status, DefaultParameterBudgetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_default_parameter_budget("code-289", "name-37")
        try:
            item.move_to(DefaultParameterBudgetStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultParameterBudgetStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_parameter_budget("code-289", "name-37")
        item.status = DefaultParameterBudgetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultParameterBudgetStatus.OPEN)


class MemoryDefaultParameterBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_parameter_budget_store()
        item = new_default_parameter_budget("code-289", "name-37")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultParameterBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_parameter_budget_engine(new_registry())
        item = new_default_parameter_budget("code-289", "name-37")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
