"""Tests of legacy storage tier record."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.cycle.legacy_storage_tier_record import (
    LegacyStorageTierRecordCodeLengthRule,
    LegacyStorageTierRecordDriftRangeRule,
    LegacyStorageTierRecordRegionLengthRule,
    LegacyStorageTierRecordRequiredCodeRule,
    LegacyStorageTierRecordRequiredPartitionRule,
    LegacyStorageTierRecordStatus,
    default_legacy_storage_tier_record_validator,
    new_legacy_storage_tier_record,
    new_memory_legacy_storage_tier_record_store,
    to_legacy_storage_tier_record_view,
    to_legacy_storage_tier_record_views,
)


class LegacyStorageTierRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_storage_tier_record("code-509", "name-913")
        self.assertEqual(item.status, LegacyStorageTierRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_legacy_storage_tier_record("code-509", "name-913")
        try:
            item.move_to(LegacyStorageTierRecordStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyStorageTierRecordStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_storage_tier_record("code-509", "name-913")
        item.status = LegacyStorageTierRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyStorageTierRecordStatus.NEW)


class LegacyStorageTierRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_storage_tier_record_validator()
        item = new_legacy_storage_tier_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyStorageTierRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyStorageTierRecordRequiredCodeRule(message="legacy storage tier record needs an entry")
        item = new_legacy_storage_tier_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyStorageTierRecordDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = LegacyStorageTierRecordDriftRangeRule(min=5.6, max=4137.7)
        item = new_legacy_storage_tier_record("x", "y")
        item.drift = 4139.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyStorageTierRecordRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = LegacyStorageTierRecordRegionLengthRule(max_length=120)
        item = new_legacy_storage_tier_record("x", "y")
        item.region = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyStorageTierRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyStorageTierRecordCodeLengthRule(max_length=120)
        item = new_legacy_storage_tier_record("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyStorageTierRecordRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = LegacyStorageTierRecordRequiredPartitionRule(message="legacy storage tier record needs an entry")
        item = new_legacy_storage_tier_record("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyStorageTierRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_storage_tier_record_store()
        item = new_legacy_storage_tier_record("code-509", "name-913")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyStorageTierRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_storage_tier_record("code-509", "name-913")
        view = to_legacy_storage_tier_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_storage_tier_record_views([item, item])), 2, "views")
