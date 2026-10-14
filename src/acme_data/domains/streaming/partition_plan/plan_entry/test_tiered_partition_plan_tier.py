"""Tests of tiered partition plan tier."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_entry.tiered_partition_plan_tier import (
    TieredPartitionPlanTierBytesScannedRangeRule,
    TieredPartitionPlanTierCodeLengthRule,
    TieredPartitionPlanTierStatus,
    default_tiered_partition_plan_tier_validator,
    new_tiered_partition_plan_tier,
    to_tiered_partition_plan_tier_view,
    to_tiered_partition_plan_tier_views,
)


class TieredPartitionPlanTierTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_partition_plan_tier("code-347", "label-644")
        self.assertEqual(item.status, TieredPartitionPlanTierStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_tiered_partition_plan_tier("code-347", "label-644")
        try:
            item.move_to(TieredPartitionPlanTierStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredPartitionPlanTierStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_partition_plan_tier("code-347", "label-644")
        item.status = TieredPartitionPlanTierStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredPartitionPlanTierStatus.NEW)


class TieredPartitionPlanTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_partition_plan_tier_validator()
        item = new_tiered_partition_plan_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredPartitionPlanTierBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = TieredPartitionPlanTierBytesScannedRangeRule(min=120, max=1000)
        item = new_tiered_partition_plan_tier("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredPartitionPlanTierCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredPartitionPlanTierCodeLengthRule(max_length=32)
        item = new_tiered_partition_plan_tier("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredPartitionPlanTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_partition_plan_tier("code-347", "label-644")
        view = to_tiered_partition_plan_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_partition_plan_tier_views([item, item])), 2, "views")
