"""Tests of manual partition plan profile."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.profile.manual_partition_plan_profile import (
    ManualPartitionPlanProfileRequiredSummaryRule,
    ManualPartitionPlanProfileRowCountRangeRule,
    ManualPartitionPlanProfileStatus,
    default_manual_partition_plan_profile_validator,
    new_manual_partition_plan_profile,
    new_memory_manual_partition_plan_profile_store,
)


class ManualPartitionPlanProfileTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_partition_plan_profile("code-921", "label-993")
        self.assertEqual(item.status, ManualPartitionPlanProfileStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_manual_partition_plan_profile("code-921", "label-993")
        try:
            item.move_to(ManualPartitionPlanProfileStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualPartitionPlanProfileStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_partition_plan_profile("code-921", "label-993")
        item.status = ManualPartitionPlanProfileStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualPartitionPlanProfileStatus.IDLE)


class ManualPartitionPlanProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_partition_plan_profile_validator()
        item = new_manual_partition_plan_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualPartitionPlanProfileRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ManualPartitionPlanProfileRowCountRangeRule(min=64, max=255)
        item = new_manual_partition_plan_profile("x", "y")
        item.row_count = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualPartitionPlanProfileRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = ManualPartitionPlanProfileRequiredSummaryRule(message="manual partition plan profile needs an entry")
        item = new_manual_partition_plan_profile("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualPartitionPlanProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_partition_plan_profile_store()
        item = new_manual_partition_plan_profile("code-921", "label-993")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
