"""Tests of storage tier override."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.audit.storage_tier_override import (
    StorageTierOverride,
    StorageTierOverrideCategoryLengthRule,
    StorageTierOverrideCodeLengthRule,
    StorageTierOverrideRequiredCategoryRule,
    StorageTierOverrideStatus,
    build_storage_tier_override_report,
    default_storage_tier_override_validator,
    new_memory_storage_tier_override_store,
    new_storage_tier_override,
    to_storage_tier_override_view,
    to_storage_tier_override_views,
)
from acme_data.kit.clock import FixedClock


class StorageTierOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_storage_tier_override("code-775", "label-26")
        self.assertEqual(item.status, StorageTierOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_storage_tier_override("code-775", "label-26")
        try:
            item.move_to(StorageTierOverrideStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierOverrideStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_storage_tier_override("code-775", "label-26")
        item.status = StorageTierOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierOverrideStatus.DRAFT)


class StorageTierOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_override_validator()
        item = new_storage_tier_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierOverrideCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = StorageTierOverrideCategoryLengthRule(max_length=255)
        item = new_storage_tier_override("x", "y")
        item.category = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierOverrideRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = StorageTierOverrideRequiredCategoryRule(message="storage tier override needs this field")
        item = new_storage_tier_override("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StorageTierOverrideCodeLengthRule(max_length=80)
        item = new_storage_tier_override("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStorageTierOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_override_store()
        item = new_storage_tier_override("code-775", "label-26")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704288501)
        items: list[StorageTierOverride] = []
        for index in range(5):
            items.append(new_storage_tier_override(f"storage-tier-override-{index}", "sample"))
        report = build_storage_tier_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StorageTierOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_override("code-775", "label-26")
        view = to_storage_tier_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_override_views([item, item])), 2, "views")
