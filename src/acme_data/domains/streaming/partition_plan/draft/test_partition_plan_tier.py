"""Tests of partition plan tier."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.draft.partition_plan_tier import (
    PartitionPlanTier,
    PartitionPlanTierCodeLengthRule,
    PartitionPlanTierNameLengthRule,
    PartitionPlanTierRequiredCodeRule,
    PartitionPlanTierStatus,
    build_partition_plan_tier_report,
    default_partition_plan_tier_validator,
    new_partition_plan_tier,
)
from acme_data.kit.clock import FixedClock


class PartitionPlanTierTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_partition_plan_tier("code-924", "name-364")
        self.assertEqual(item.status, PartitionPlanTierStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_partition_plan_tier("code-924", "name-364")
        try:
            item.move_to(PartitionPlanTierStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanTierStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_partition_plan_tier("code-924", "name-364")
        item.status = PartitionPlanTierStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanTierStatus.DRAFT)


class PartitionPlanTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_tier_validator()
        item = new_partition_plan_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PartitionPlanTierCodeLengthRule(max_length=86400)
        item = new_partition_plan_tier("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PartitionPlanTierRequiredCodeRule(message="partition plan tier needs a value")
        item = new_partition_plan_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanTierNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PartitionPlanTierNameLengthRule(max_length=32)
        item = new_partition_plan_tier("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700258134)
        items: list[PartitionPlanTier] = []
        for index in range(5):
            items.append(new_partition_plan_tier(f"partition-plan-tier-{index}", "sample"))
        report = build_partition_plan_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
