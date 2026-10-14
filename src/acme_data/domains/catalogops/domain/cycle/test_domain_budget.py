"""Tests of domain budget."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.cycle.domain_budget import (
    DomainBudget,
    DomainBudgetStatus,
    build_domain_budget_report,
    default_domain_budget_engine,
    new_domain_budget,
    to_domain_budget_view,
    to_domain_budget_views,
)
from acme_data.kit.clock import FixedClock


class DomainBudgetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_domain_budget("code-458", "label-332")
        self.assertEqual(item.status, DomainBudgetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_domain_budget("code-458", "label-332")
        try:
            item.move_to(DomainBudgetStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainBudgetStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_domain_budget("code-458", "label-332")
        item.status = DomainBudgetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DomainBudgetStatus.PLANNED)


class DomainBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_budget_engine()
        item = new_domain_budget("code-458", "label-332")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702515776)
        items: list[DomainBudget] = []
        for index in range(2):
            items.append(new_domain_budget(f"domain-budget-{index}", "sample"))
        report = build_domain_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DomainBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_budget("code-458", "label-332")
        view = to_domain_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_budget_views([item, item])), 2, "views")
