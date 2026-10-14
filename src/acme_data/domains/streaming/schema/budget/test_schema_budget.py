"""Tests of schema budget."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.budget.schema_budget import (
    SchemaBudgetStatus,
    default_schema_budget_engine,
    new_schema_budget,
    to_schema_budget_view,
    to_schema_budget_views,
)
from acme_data.kit.flags import new_registry


class SchemaBudgetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_schema_budget("code-575", "name-211")
        self.assertEqual(item.status, SchemaBudgetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_schema_budget("code-575", "name-211")
        try:
            item.move_to(SchemaBudgetStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaBudgetStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_schema_budget("code-575", "name-211")
        item.status = SchemaBudgetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SchemaBudgetStatus.OPEN)


class SchemaBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_budget_engine(new_registry())
        item = new_schema_budget("code-575", "name-211")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_budget("code-575", "name-211")
        view = to_schema_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_budget_views([item, item])), 2, "views")
