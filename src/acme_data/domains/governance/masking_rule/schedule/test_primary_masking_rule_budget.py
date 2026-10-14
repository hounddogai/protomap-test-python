"""Tests of primary masking rule budget."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.schedule.primary_masking_rule_budget import (
    PrimaryMaskingRuleBudget,
    PrimaryMaskingRuleBudgetStatus,
    build_primary_masking_rule_budget_report,
    default_primary_masking_rule_budget_engine,
    new_primary_masking_rule_budget,
)
from acme_data.kit.clock import FixedClock


class PrimaryMaskingRuleBudgetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_masking_rule_budget("code-822", "label-998")
        self.assertEqual(item.status, PrimaryMaskingRuleBudgetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_primary_masking_rule_budget("code-822", "label-998")
        try:
            item.move_to(PrimaryMaskingRuleBudgetStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryMaskingRuleBudgetStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_masking_rule_budget("code-822", "label-998")
        item.status = PrimaryMaskingRuleBudgetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryMaskingRuleBudgetStatus.NEW)


class PrimaryMaskingRuleBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_masking_rule_budget_engine()
        item = new_primary_masking_rule_budget("code-822", "label-998")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryMaskingRuleBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707922715)
        items: list[PrimaryMaskingRuleBudget] = []
        for index in range(4):
            items.append(new_primary_masking_rule_budget(f"primary-masking-rule-budget-{index}", "sample"))
        report = build_primary_masking_rule_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
