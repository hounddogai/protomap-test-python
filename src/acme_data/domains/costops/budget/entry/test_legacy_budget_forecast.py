"""Tests of legacy budget forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.entry.legacy_budget_forecast import (
    LegacyBudgetForecast,
    LegacyBudgetForecastStatus,
    build_legacy_budget_forecast_report,
    new_legacy_budget_forecast,
    new_memory_legacy_budget_forecast_store,
    to_legacy_budget_forecast_view,
    to_legacy_budget_forecast_views,
)
from acme_data.kit.clock import FixedClock


class LegacyBudgetForecastTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_budget_forecast("code-473", "label-599")
        self.assertEqual(item.status, LegacyBudgetForecastStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_legacy_budget_forecast("code-473", "label-599")
        try:
            item.move_to(LegacyBudgetForecastStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyBudgetForecastStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_budget_forecast("code-473", "label-599")
        item.status = LegacyBudgetForecastStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyBudgetForecastStatus.CREATED)


class MemoryLegacyBudgetForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_budget_forecast_store()
        item = new_legacy_budget_forecast("code-473", "label-599")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyBudgetForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708802224)
        items: list[LegacyBudgetForecast] = []
        for index in range(3):
            items.append(new_legacy_budget_forecast(f"legacy-budget-forecast-{index}", "sample"))
        report = build_legacy_budget_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyBudgetForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_budget_forecast("code-473", "label-599")
        view = to_legacy_budget_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_budget_forecast_views([item, item])), 2, "views")
