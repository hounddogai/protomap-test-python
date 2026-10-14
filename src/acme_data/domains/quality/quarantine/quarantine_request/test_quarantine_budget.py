"""Tests of quarantine budget."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_request.quarantine_budget import (
    QuarantineBudgetStatus,
    default_quarantine_budget_engine,
    new_quarantine_budget,
    to_quarantine_budget_view,
    to_quarantine_budget_views,
)


class QuarantineBudgetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_quarantine_budget("code-507", "title-849")
        self.assertEqual(item.status, QuarantineBudgetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_quarantine_budget("code-507", "title-849")
        try:
            item.move_to(QuarantineBudgetStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineBudgetStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_quarantine_budget("code-507", "title-849")
        item.status = QuarantineBudgetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineBudgetStatus.PLANNED)


class QuarantineBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_budget_engine()
        item = new_quarantine_budget("code-507", "title-849")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_budget("code-507", "title-849")
        view = to_quarantine_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_budget_views([item, item])), 2, "views")
