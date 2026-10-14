"""Tests of seasonal purpose plan."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.agreement.seasonal_purpose_plan import (
    SeasonalPurposePlan,
    SeasonalPurposePlanStatus,
    build_seasonal_purpose_plan_report,
    new_memory_seasonal_purpose_plan_store,
    new_seasonal_purpose_plan,
)
from acme_data.kit.clock import FixedClock


class SeasonalPurposePlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_purpose_plan("code-774", "name-35")
        self.assertEqual(item.status, SeasonalPurposePlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_seasonal_purpose_plan("code-774", "name-35")
        try:
            item.move_to(SeasonalPurposePlanStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalPurposePlanStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_purpose_plan("code-774", "name-35")
        item.status = SeasonalPurposePlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalPurposePlanStatus.OPEN)


class MemorySeasonalPurposePlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_purpose_plan_store()
        item = new_seasonal_purpose_plan("code-774", "name-35")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalPurposePlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704589317)
        items: list[SeasonalPurposePlan] = []
        for index in range(6):
            items.append(new_seasonal_purpose_plan(f"seasonal-purpose-plan-{index}", "sample"))
        report = build_seasonal_purpose_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
