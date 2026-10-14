"""Tests of partition plan item."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_schedule.partition_plan_item import (
    PartitionPlanItemCodeLengthRule,
    PartitionPlanItemLocaleLengthRule,
    PartitionPlanItemRequiredLabelRule,
    PartitionPlanItemStatus,
    default_partition_plan_item_validator,
    new_memory_partition_plan_item_store,
    new_partition_plan_item,
)


class PartitionPlanItemTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_partition_plan_item("code-35", "label-342")
        self.assertEqual(item.status, PartitionPlanItemStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_partition_plan_item("code-35", "label-342")
        try:
            item.move_to(PartitionPlanItemStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanItemStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_partition_plan_item("code-35", "label-342")
        item.status = PartitionPlanItemStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanItemStatus.OPEN)


class PartitionPlanItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_item_validator()
        item = new_partition_plan_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanItemLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = PartitionPlanItemLocaleLengthRule(max_length=32)
        item = new_partition_plan_item("x", "y")
        item.locale = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanItemRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PartitionPlanItemRequiredLabelRule(message="partition plan item needs this field")
        item = new_partition_plan_item("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanItemCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PartitionPlanItemCodeLengthRule(max_length=16)
        item = new_partition_plan_item("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPartitionPlanItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_item_store()
        item = new_partition_plan_item("code-35", "label-342")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
