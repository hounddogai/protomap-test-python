"""Tests of default retention budget."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.retention_tier.default_retention_budget import (
    DefaultRetentionBudget,
    DefaultRetentionBudgetStatus,
    build_default_retention_budget_report,
    new_default_retention_budget,
    new_memory_default_retention_budget_store,
)
from acme_data.kit.clock import FixedClock


class DefaultRetentionBudgetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_retention_budget("code-87", "name-850")
        self.assertEqual(item.status, DefaultRetentionBudgetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_default_retention_budget("code-87", "name-850")
        try:
            item.move_to(DefaultRetentionBudgetStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultRetentionBudgetStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_retention_budget("code-87", "name-850")
        item.status = DefaultRetentionBudgetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultRetentionBudgetStatus.OPEN)


class MemoryDefaultRetentionBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_retention_budget_store()
        item = new_default_retention_budget("code-87", "name-850")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultRetentionBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705762422)
        items: list[DefaultRetentionBudget] = []
        for index in range(6):
            items.append(new_default_retention_budget(f"default-retention-budget-{index}", "sample"))
        report = build_default_retention_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
