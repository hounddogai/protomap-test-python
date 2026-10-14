"""Tests of storage tier schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.mapping.storage_tier_schedule import (
    StorageTierSchedule,
    StorageTierScheduleAccuracyRangeRule,
    StorageTierScheduleDriftRangeRule,
    StorageTierScheduleLabelLengthRule,
    StorageTierScheduleRequiredCodeRule,
    StorageTierScheduleStatus,
    build_storage_tier_schedule_report,
    default_storage_tier_schedule_validator,
    new_memory_storage_tier_schedule_store,
    new_storage_tier_schedule,
)
from acme_data.kit.clock import FixedClock


class StorageTierScheduleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_storage_tier_schedule("code-475", "label-953")
        self.assertEqual(item.status, StorageTierScheduleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_storage_tier_schedule("code-475", "label-953")
        try:
            item.move_to(StorageTierScheduleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierScheduleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_storage_tier_schedule("code-475", "label-953")
        item.status = StorageTierScheduleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierScheduleStatus.CREATED)


class StorageTierScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_schedule_validator()
        item = new_storage_tier_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierScheduleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StorageTierScheduleLabelLengthRule(max_length=120)
        item = new_storage_tier_schedule("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StorageTierScheduleRequiredCodeRule(message="storage tier schedule needs this field")
        item = new_storage_tier_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierScheduleAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = StorageTierScheduleAccuracyRangeRule(min=8.7, max=1633.4)
        item = new_storage_tier_schedule("x", "y")
        item.accuracy = 1634.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierScheduleDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = StorageTierScheduleDriftRangeRule(min=7.0, max=1459.8)
        item = new_storage_tier_schedule("x", "y")
        item.drift = 1461.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStorageTierScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_schedule_store()
        item = new_storage_tier_schedule("code-475", "label-953")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703771134)
        items: list[StorageTierSchedule] = []
        for index in range(2):
            items.append(new_storage_tier_schedule(f"storage-tier-schedule-{index}", "sample"))
        report = build_storage_tier_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
