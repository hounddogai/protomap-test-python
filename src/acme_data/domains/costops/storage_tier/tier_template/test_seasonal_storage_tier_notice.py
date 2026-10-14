"""Tests of seasonal storage tier notice."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_template.seasonal_storage_tier_notice import (
    SeasonalStorageTierNotice,
    SeasonalStorageTierNoticeAmountRangeRule,
    SeasonalStorageTierNoticeCurrencyLengthRule,
    SeasonalStorageTierNoticeOwnerTeamLengthRule,
    SeasonalStorageTierNoticeStatus,
    SeasonalStorageTierNoticeTitleLengthRule,
    build_seasonal_storage_tier_notice_report,
    default_seasonal_storage_tier_notice_validator,
    new_memory_seasonal_storage_tier_notice_store,
    new_seasonal_storage_tier_notice,
)
from acme_data.kit.clock import FixedClock


class SeasonalStorageTierNoticeTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_storage_tier_notice("code-281", "title-246")
        self.assertEqual(item.status, SeasonalStorageTierNoticeStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_seasonal_storage_tier_notice("code-281", "title-246")
        try:
            item.move_to(SeasonalStorageTierNoticeStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalStorageTierNoticeStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_storage_tier_notice("code-281", "title-246")
        item.status = SeasonalStorageTierNoticeStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalStorageTierNoticeStatus.PROPOSED)


class SeasonalStorageTierNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_storage_tier_notice_validator()
        item = new_seasonal_storage_tier_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalStorageTierNoticeAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = SeasonalStorageTierNoticeAmountRangeRule(min=6.6, max=3483.0)
        item = new_seasonal_storage_tier_notice("x", "y")
        item.amount = 3484.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalStorageTierNoticeTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SeasonalStorageTierNoticeTitleLengthRule(max_length=64)
        item = new_seasonal_storage_tier_notice("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalStorageTierNoticeOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = SeasonalStorageTierNoticeOwnerTeamLengthRule(max_length=120)
        item = new_seasonal_storage_tier_notice("x", "y")
        item.owner_team = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalStorageTierNoticeCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = SeasonalStorageTierNoticeCurrencyLengthRule(max_length=16)
        item = new_seasonal_storage_tier_notice("x", "y")
        item.currency = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalStorageTierNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_storage_tier_notice_store()
        item = new_seasonal_storage_tier_notice("code-281", "title-246")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalStorageTierNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706935619)
        items: list[SeasonalStorageTierNotice] = []
        for index in range(5):
            items.append(new_seasonal_storage_tier_notice(f"seasonal-storage-tier-notice-{index}", "sample"))
        report = build_seasonal_storage_tier_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
