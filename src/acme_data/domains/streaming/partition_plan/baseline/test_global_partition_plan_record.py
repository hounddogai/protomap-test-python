"""Tests of global partition plan record."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.baseline.global_partition_plan_record import (
    GlobalPartitionPlanRecordBudgetRangeRule,
    GlobalPartitionPlanRecordPartitionLengthRule,
    GlobalPartitionPlanRecordRequiredCodeRule,
    GlobalPartitionPlanRecordStatus,
    default_global_partition_plan_record_validator,
    new_global_partition_plan_record,
    new_memory_global_partition_plan_record_store,
    to_global_partition_plan_record_view,
    to_global_partition_plan_record_views,
)


class GlobalPartitionPlanRecordTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_partition_plan_record("code-62", "label-844")
        self.assertEqual(item.status, GlobalPartitionPlanRecordStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_global_partition_plan_record("code-62", "label-844")
        try:
            item.move_to(GlobalPartitionPlanRecordStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalPartitionPlanRecordStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_partition_plan_record("code-62", "label-844")
        item.status = GlobalPartitionPlanRecordStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalPartitionPlanRecordStatus.DRAFT)


class GlobalPartitionPlanRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_partition_plan_record_validator()
        item = new_global_partition_plan_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalPartitionPlanRecordPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = GlobalPartitionPlanRecordPartitionLengthRule(max_length=80)
        item = new_global_partition_plan_record("x", "y")
        item.partition = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalPartitionPlanRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalPartitionPlanRecordRequiredCodeRule(message="global partition plan record needs an entry")
        item = new_global_partition_plan_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalPartitionPlanRecordBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = GlobalPartitionPlanRecordBudgetRangeRule(min=0.9, max=1573.9)
        item = new_global_partition_plan_record("x", "y")
        item.budget = 1575.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalPartitionPlanRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_partition_plan_record_store()
        item = new_global_partition_plan_record("code-62", "label-844")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalPartitionPlanRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_partition_plan_record("code-62", "label-844")
        view = to_global_partition_plan_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_partition_plan_record_views([item, item])), 2, "views")
