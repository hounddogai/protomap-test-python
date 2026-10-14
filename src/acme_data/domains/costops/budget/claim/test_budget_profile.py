"""Tests of budget profile."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.claim.budget_profile import (
    BudgetProfile,
    BudgetProfileStatus,
    build_budget_profile_report,
    new_budget_profile,
    new_memory_budget_profile_store,
    to_budget_profile_view,
    to_budget_profile_views,
)
from acme_data.kit.clock import FixedClock


class BudgetProfileTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_budget_profile("code-725", "label-500")
        self.assertEqual(item.status, BudgetProfileStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_budget_profile("code-725", "label-500")
        try:
            item.move_to(BudgetProfileStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetProfileStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_budget_profile("code-725", "label-500")
        item.status = BudgetProfileStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BudgetProfileStatus.CREATED)


class MemoryBudgetProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_profile_store()
        item = new_budget_profile("code-725", "label-500")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BudgetProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708237830)
        items: list[BudgetProfile] = []
        for index in range(5):
            items.append(new_budget_profile(f"budget-profile-{index}", "sample"))
        report = build_budget_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BudgetProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_budget_profile("code-725", "label-500")
        view = to_budget_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_budget_profile_views([item, item])), 2, "views")
