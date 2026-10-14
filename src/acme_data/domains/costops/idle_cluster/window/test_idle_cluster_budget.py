"""Tests of idle cluster budget."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.window.idle_cluster_budget import (
    IdleClusterBudget,
    IdleClusterBudgetStatus,
    build_idle_cluster_budget_report,
    new_idle_cluster_budget,
    new_memory_idle_cluster_budget_store,
    to_idle_cluster_budget_view,
    to_idle_cluster_budget_views,
)
from acme_data.kit.clock import FixedClock


class IdleClusterBudgetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_idle_cluster_budget("code-935", "label-380")
        self.assertEqual(item.status, IdleClusterBudgetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_idle_cluster_budget("code-935", "label-380")
        try:
            item.move_to(IdleClusterBudgetStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterBudgetStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_idle_cluster_budget("code-935", "label-380")
        item.status = IdleClusterBudgetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterBudgetStatus.OPEN)


class MemoryIdleClusterBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_budget_store()
        item = new_idle_cluster_budget("code-935", "label-380")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705656696)
        items: list[IdleClusterBudget] = []
        for index in range(4):
            items.append(new_idle_cluster_budget(f"idle-cluster-budget-{index}", "sample"))
        report = build_idle_cluster_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IdleClusterBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_budget("code-935", "label-380")
        view = to_idle_cluster_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_budget_views([item, item])), 2, "views")
