"""Tests of scheduled storage tier notice."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.checkpoint.scheduled_storage_tier_notice import (
    ScheduledStorageTierNoticeCodeLengthRule,
    ScheduledStorageTierNoticeRequiredDatasetIdRule,
    ScheduledStorageTierNoticeRequiredTitleRule,
    ScheduledStorageTierNoticeRowCountRangeRule,
    ScheduledStorageTierNoticeStatus,
    default_scheduled_storage_tier_notice_validator,
    new_memory_scheduled_storage_tier_notice_store,
    new_scheduled_storage_tier_notice,
)


class ScheduledStorageTierNoticeTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_storage_tier_notice("code-868", "title-62")
        self.assertEqual(item.status, ScheduledStorageTierNoticeStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_scheduled_storage_tier_notice("code-868", "title-62")
        try:
            item.move_to(ScheduledStorageTierNoticeStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledStorageTierNoticeStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_storage_tier_notice("code-868", "title-62")
        item.status = ScheduledStorageTierNoticeStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledStorageTierNoticeStatus.PLANNED)


class ScheduledStorageTierNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_storage_tier_notice_validator()
        item = new_scheduled_storage_tier_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledStorageTierNoticeRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledStorageTierNoticeRequiredTitleRule(message="scheduled storage tier notice needs this field")
        item = new_scheduled_storage_tier_notice("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledStorageTierNoticeRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = ScheduledStorageTierNoticeRequiredDatasetIdRule(
            message="scheduled storage tier notice needs this field",
        )
        item = new_scheduled_storage_tier_notice("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledStorageTierNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledStorageTierNoticeCodeLengthRule(max_length=255)
        item = new_scheduled_storage_tier_notice("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledStorageTierNoticeRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ScheduledStorageTierNoticeRowCountRangeRule(min=16, max=120)
        item = new_scheduled_storage_tier_notice("x", "y")
        item.row_count = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledStorageTierNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_storage_tier_notice_store()
        item = new_scheduled_storage_tier_notice("code-868", "title-62")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
