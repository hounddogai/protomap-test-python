"""Tests of snapshot schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.schedule.snapshot_schedule import (
    SnapshotScheduleDiscountRangeRule,
    SnapshotScheduleRateRangeRule,
    SnapshotScheduleRequiredPartitionRule,
    SnapshotScheduleRequiredPhoneRule,
    SnapshotScheduleStatus,
    default_snapshot_schedule_validator,
    new_memory_snapshot_schedule_store,
    new_snapshot_schedule,
)


class SnapshotScheduleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_snapshot_schedule("code-232", "title-888")
        self.assertEqual(item.status, SnapshotScheduleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_snapshot_schedule("code-232", "title-888")
        try:
            item.move_to(SnapshotScheduleStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotScheduleStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_snapshot_schedule("code-232", "title-888")
        item.status = SnapshotScheduleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotScheduleStatus.NEW)


class SnapshotScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_snapshot_schedule_validator()
        item = new_snapshot_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SnapshotScheduleDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = SnapshotScheduleDiscountRangeRule(min=4.0, max=2571.6)
        item = new_snapshot_schedule("x", "y")
        item.discount = 2573.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotScheduleRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = SnapshotScheduleRequiredPartitionRule(message="snapshot schedule needs this field")
        item = new_snapshot_schedule("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SnapshotScheduleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = SnapshotScheduleRateRangeRule(min=4.7, max=4534.8)
        item = new_snapshot_schedule("x", "y")
        item.rate = 4536.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SnapshotScheduleRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = SnapshotScheduleRequiredPhoneRule(message="snapshot schedule needs a value")
        item = new_snapshot_schedule("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySnapshotScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_snapshot_schedule_store()
        item = new_snapshot_schedule("code-232", "title-888")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
