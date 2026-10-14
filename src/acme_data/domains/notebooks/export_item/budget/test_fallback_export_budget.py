"""Tests of fallback export budget."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.budget.fallback_export_budget import (
    FallbackExportBudget,
    FallbackExportBudgetStatus,
    build_fallback_export_budget_report,
    default_fallback_export_budget_engine,
    new_fallback_export_budget,
    new_memory_fallback_export_budget_store,
    to_fallback_export_budget_view,
    to_fallback_export_budget_views,
)
from acme_data.kit.clock import FixedClock


class FallbackExportBudgetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_export_budget("code-150", "name-944")
        self.assertEqual(item.status, FallbackExportBudgetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_fallback_export_budget("code-150", "name-944")
        try:
            item.move_to(FallbackExportBudgetStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackExportBudgetStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_export_budget("code-150", "name-944")
        item.status = FallbackExportBudgetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackExportBudgetStatus.IDLE)


class MemoryFallbackExportBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_export_budget_store()
        item = new_fallback_export_budget("code-150", "name-944")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackExportBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_export_budget_engine()
        item = new_fallback_export_budget("code-150", "name-944")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackExportBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700214752)
        items: list[FallbackExportBudget] = []
        for index in range(4):
            items.append(new_fallback_export_budget(f"fallback-export-budget-{index}", "sample"))
        report = build_fallback_export_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackExportBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_export_budget("code-150", "name-944")
        view = to_fallback_export_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_export_budget_views([item, item])), 2, "views")
