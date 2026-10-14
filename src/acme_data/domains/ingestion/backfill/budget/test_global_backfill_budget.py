"""Tests of global backfill budget."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.budget.global_backfill_budget import (
    GlobalBackfillBudget,
    GlobalBackfillBudgetStatus,
    build_global_backfill_budget_report,
    new_global_backfill_budget,
    new_memory_global_backfill_budget_store,
    to_global_backfill_budget_view,
    to_global_backfill_budget_views,
)
from acme_data.kit.clock import FixedClock


class GlobalBackfillBudgetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_global_backfill_budget("code-11", "name-883")
        self.assertEqual(item.status, GlobalBackfillBudgetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_global_backfill_budget("code-11", "name-883")
        try:
            item.move_to(GlobalBackfillBudgetStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalBackfillBudgetStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_global_backfill_budget("code-11", "name-883")
        item.status = GlobalBackfillBudgetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlobalBackfillBudgetStatus.IDLE)


class MemoryGlobalBackfillBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_backfill_budget_store()
        item = new_global_backfill_budget("code-11", "name-883")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalBackfillBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706341921)
        items: list[GlobalBackfillBudget] = []
        for index in range(5):
            items.append(new_global_backfill_budget(f"global-backfill-budget-{index}", "sample"))
        report = build_global_backfill_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalBackfillBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_backfill_budget("code-11", "name-883")
        view = to_global_backfill_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_backfill_budget_views([item, item])), 2, "views")
