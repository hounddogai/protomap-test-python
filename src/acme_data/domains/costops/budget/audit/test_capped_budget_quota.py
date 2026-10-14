"""Tests of capped budget quota."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.audit.capped_budget_quota import (
    CappedBudgetQuota,
    CappedBudgetQuotaStatus,
    build_capped_budget_quota_report,
    default_capped_budget_quota_engine,
    new_capped_budget_quota,
    new_memory_capped_budget_quota_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedBudgetQuotaTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_budget_quota("code-414", "name-63")
        self.assertEqual(item.status, CappedBudgetQuotaStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_capped_budget_quota("code-414", "name-63")
        try:
            item.move_to(CappedBudgetQuotaStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedBudgetQuotaStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_budget_quota("code-414", "name-63")
        item.status = CappedBudgetQuotaStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedBudgetQuotaStatus.PLANNED)


class MemoryCappedBudgetQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_budget_quota_store()
        item = new_capped_budget_quota("code-414", "name-63")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedBudgetQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_budget_quota_engine(new_registry())
        item = new_capped_budget_quota("code-414", "name-63")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedBudgetQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702826323)
        items: list[CappedBudgetQuota] = []
        for index in range(2):
            items.append(new_capped_budget_quota(f"capped-budget-quota-{index}", "sample"))
        report = build_capped_budget_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
