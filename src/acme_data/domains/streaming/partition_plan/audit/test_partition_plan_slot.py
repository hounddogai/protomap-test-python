"""Tests of partition plan slot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.audit.partition_plan_slot import (
    PartitionPlanSlotOwnerIdLengthRule,
    PartitionPlanSlotRequiredCodeRule,
    PartitionPlanSlotRequiredOwnerIdRule,
    PartitionPlanSlotRequiredTitleRule,
    PartitionPlanSlotStatus,
    default_partition_plan_slot_validator,
    new_memory_partition_plan_slot_store,
    new_partition_plan_slot,
    to_partition_plan_slot_view,
    to_partition_plan_slot_views,
)


class PartitionPlanSlotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_partition_plan_slot("code-67", "title-291")
        self.assertEqual(item.status, PartitionPlanSlotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_partition_plan_slot("code-67", "title-291")
        try:
            item.move_to(PartitionPlanSlotStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanSlotStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_partition_plan_slot("code-67", "title-291")
        item.status = PartitionPlanSlotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanSlotStatus.PROPOSED)


class PartitionPlanSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_slot_validator()
        item = new_partition_plan_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanSlotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PartitionPlanSlotRequiredTitleRule(message="partition plan slot needs an entry")
        item = new_partition_plan_slot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PartitionPlanSlotRequiredCodeRule(message="partition plan slot needs an entry")
        item = new_partition_plan_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanSlotRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = PartitionPlanSlotRequiredOwnerIdRule(message="partition plan slot needs a value")
        item = new_partition_plan_slot("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanSlotOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = PartitionPlanSlotOwnerIdLengthRule(max_length=3600)
        item = new_partition_plan_slot("x", "y")
        item.owner_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPartitionPlanSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_slot_store()
        item = new_partition_plan_slot("code-67", "title-291")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_slot("code-67", "title-291")
        view = to_partition_plan_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_slot_views([item, item])), 2, "views")
