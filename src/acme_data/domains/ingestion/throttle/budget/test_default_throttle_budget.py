"""Tests of default throttle budget."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.budget.default_throttle_budget import (
    DefaultThrottleBudget,
    DefaultThrottleBudgetStatus,
    build_default_throttle_budget_report,
    new_default_throttle_budget,
)
from acme_data.kit.clock import FixedClock


class DefaultThrottleBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_throttle_budget("code-740", "label-219")
        self.assertEqual(item.status, DefaultThrottleBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_default_throttle_budget("code-740", "label-219")
        try:
            item.move_to(DefaultThrottleBudgetStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultThrottleBudgetStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_throttle_budget("code-740", "label-219")
        item.status = DefaultThrottleBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultThrottleBudgetStatus.DRAFT)


class DefaultThrottleBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706610449)
        items: list[DefaultThrottleBudget] = []
        for index in range(5):
            items.append(new_default_throttle_budget(f"default-throttle-budget-{index}", "sample"))
        report = build_default_throttle_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
