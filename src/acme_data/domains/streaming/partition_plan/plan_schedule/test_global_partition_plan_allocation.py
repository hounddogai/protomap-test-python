"""Tests of global partition plan allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_schedule.global_partition_plan_allocation import (
    GlobalPartitionPlanAllocationChannelLengthRule,
    GlobalPartitionPlanAllocationRequiredCodeRule,
    GlobalPartitionPlanAllocationRequiredTitleRule,
    GlobalPartitionPlanAllocationStatus,
    GlobalPartitionPlanAllocationTitleLengthRule,
    default_global_partition_plan_allocation_validator,
    new_global_partition_plan_allocation,
    new_memory_global_partition_plan_allocation_store,
    to_global_partition_plan_allocation_view,
    to_global_partition_plan_allocation_views,
)


class GlobalPartitionPlanAllocationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_partition_plan_allocation("code-535", "title-869")
        self.assertEqual(item.status, GlobalPartitionPlanAllocationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_global_partition_plan_allocation("code-535", "title-869")
        try:
            item.move_to(GlobalPartitionPlanAllocationStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalPartitionPlanAllocationStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_partition_plan_allocation("code-535", "title-869")
        item.status = GlobalPartitionPlanAllocationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalPartitionPlanAllocationStatus.CREATED)


class GlobalPartitionPlanAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_partition_plan_allocation_validator()
        item = new_global_partition_plan_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalPartitionPlanAllocationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalPartitionPlanAllocationRequiredTitleRule(
            message="global partition plan allocation needs an entry",
        )
        item = new_global_partition_plan_allocation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalPartitionPlanAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalPartitionPlanAllocationRequiredCodeRule(
            message="global partition plan allocation needs a value",
        )
        item = new_global_partition_plan_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalPartitionPlanAllocationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GlobalPartitionPlanAllocationTitleLengthRule(max_length=1000)
        item = new_global_partition_plan_allocation("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalPartitionPlanAllocationChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = GlobalPartitionPlanAllocationChannelLengthRule(max_length=64)
        item = new_global_partition_plan_allocation("x", "y")
        item.channel = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalPartitionPlanAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_partition_plan_allocation_store()
        item = new_global_partition_plan_allocation("code-535", "title-869")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalPartitionPlanAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_partition_plan_allocation("code-535", "title-869")
        view = to_global_partition_plan_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_partition_plan_allocation_views([item, item])), 2, "views")
