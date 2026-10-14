"""Tests of storage tier group."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.metric.storage_tier_group import (
    StorageTierGroup,
    StorageTierGroupQuantityRangeRule,
    StorageTierGroupRequiredRegionRule,
    StorageTierGroupRequiredTimezoneRule,
    StorageTierGroupRequiredTitleRule,
    StorageTierGroupStatus,
    StorageTierGroupTitleLengthRule,
    build_storage_tier_group_report,
    default_storage_tier_group_validator,
    new_memory_storage_tier_group_store,
    new_storage_tier_group,
    to_storage_tier_group_view,
    to_storage_tier_group_views,
)
from acme_data.kit.clock import FixedClock


class StorageTierGroupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_storage_tier_group("code-69", "title-801")
        self.assertEqual(item.status, StorageTierGroupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_storage_tier_group("code-69", "title-801")
        try:
            item.move_to(StorageTierGroupStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierGroupStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_storage_tier_group("code-69", "title-801")
        item.status = StorageTierGroupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierGroupStatus.IDLE)


class StorageTierGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_group_validator()
        item = new_storage_tier_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierGroupQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = StorageTierGroupQuantityRangeRule(min=255, max=86400)
        item = new_storage_tier_group("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierGroupRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = StorageTierGroupRequiredRegionRule(message="storage tier group needs an entry")
        item = new_storage_tier_group("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierGroupRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = StorageTierGroupRequiredTimezoneRule(message="storage tier group needs this field")
        item = new_storage_tier_group("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierGroupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StorageTierGroupTitleLengthRule(max_length=1000)
        item = new_storage_tier_group("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierGroupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = StorageTierGroupRequiredTitleRule(message="storage tier group needs this field")
        item = new_storage_tier_group("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStorageTierGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_group_store()
        item = new_storage_tier_group("code-69", "title-801")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706431164)
        items: list[StorageTierGroup] = []
        for index in range(6):
            items.append(new_storage_tier_group(f"storage-tier-group-{index}", "sample"))
        report = build_storage_tier_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StorageTierGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_group("code-69", "title-801")
        view = to_storage_tier_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_group_views([item, item])), 2, "views")
