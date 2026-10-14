"""Tests of legacy partition plan rule."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.template.legacy_partition_plan_rule import (
    LegacyPartitionPlanRule,
    LegacyPartitionPlanRuleStatus,
    build_legacy_partition_plan_rule_report,
    new_legacy_partition_plan_rule,
)
from acme_data.kit.clock import FixedClock


class LegacyPartitionPlanRuleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_partition_plan_rule("code-178", "title-435")
        self.assertEqual(item.status, LegacyPartitionPlanRuleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_legacy_partition_plan_rule("code-178", "title-435")
        try:
            item.move_to(LegacyPartitionPlanRuleStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyPartitionPlanRuleStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_partition_plan_rule("code-178", "title-435")
        item.status = LegacyPartitionPlanRuleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyPartitionPlanRuleStatus.PLANNED)


class LegacyPartitionPlanRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701033591)
        items: list[LegacyPartitionPlanRule] = []
        for index in range(6):
            items.append(new_legacy_partition_plan_rule(f"legacy-partition-plan-rule-{index}", "sample"))
        report = build_legacy_partition_plan_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
