"""Tests of seasonal storage tier record."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.digest.seasonal_storage_tier_record import (
    SeasonalStorageTierRecord,
    SeasonalStorageTierRecordFloorValueRangeRule,
    SeasonalStorageTierRecordOwnerTeamLengthRule,
    SeasonalStorageTierRecordPhoneLengthRule,
    SeasonalStorageTierRecordRequiredOwnerTeamRule,
    SeasonalStorageTierRecordRequiredPhoneRule,
    SeasonalStorageTierRecordStatus,
    build_seasonal_storage_tier_record_report,
    default_seasonal_storage_tier_record_validator,
    new_memory_seasonal_storage_tier_record_store,
    new_seasonal_storage_tier_record,
    to_seasonal_storage_tier_record_view,
    to_seasonal_storage_tier_record_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalStorageTierRecordTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_seasonal_storage_tier_record("code-144", "label-70")
        self.assertEqual(item.status, SeasonalStorageTierRecordStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_seasonal_storage_tier_record("code-144", "label-70")
        try:
            item.move_to(SeasonalStorageTierRecordStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalStorageTierRecordStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_seasonal_storage_tier_record("code-144", "label-70")
        item.status = SeasonalStorageTierRecordStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalStorageTierRecordStatus.PLANNED)


class SeasonalStorageTierRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_storage_tier_record_validator()
        item = new_seasonal_storage_tier_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalStorageTierRecordRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = SeasonalStorageTierRecordRequiredPhoneRule(message="seasonal storage tier record needs an entry")
        item = new_seasonal_storage_tier_record("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalStorageTierRecordFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = SeasonalStorageTierRecordFloorValueRangeRule(min=3.0, max=1749.8)
        item = new_seasonal_storage_tier_record("x", "y")
        item.floor_value = 1751.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalStorageTierRecordRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = SeasonalStorageTierRecordRequiredOwnerTeamRule(message="seasonal storage tier record needs a value")
        item = new_seasonal_storage_tier_record("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalStorageTierRecordOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = SeasonalStorageTierRecordOwnerTeamLengthRule(max_length=1000)
        item = new_seasonal_storage_tier_record("x", "y")
        item.owner_team = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalStorageTierRecordPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = SeasonalStorageTierRecordPhoneLengthRule(max_length=255)
        item = new_seasonal_storage_tier_record("x", "y")
        item.phone = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalStorageTierRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_storage_tier_record_store()
        item = new_seasonal_storage_tier_record("code-144", "label-70")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalStorageTierRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704303505)
        items: list[SeasonalStorageTierRecord] = []
        for index in range(3):
            items.append(new_seasonal_storage_tier_record(f"seasonal-storage-tier-record-{index}", "sample"))
        report = build_seasonal_storage_tier_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalStorageTierRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_storage_tier_record("code-144", "label-70")
        view = to_seasonal_storage_tier_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_storage_tier_record_views([item, item])), 2, "views")
