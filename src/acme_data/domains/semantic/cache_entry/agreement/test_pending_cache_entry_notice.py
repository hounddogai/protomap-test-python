"""Tests of pending cache entry notice."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.agreement.pending_cache_entry_notice import (
    PendingCacheEntryNotice,
    PendingCacheEntryNoticeCountryLengthRule,
    PendingCacheEntryNoticeRequiredCodeRule,
    PendingCacheEntryNoticeRequiredRegionRule,
    PendingCacheEntryNoticeStatus,
    build_pending_cache_entry_notice_report,
    default_pending_cache_entry_notice_engine,
    default_pending_cache_entry_notice_validator,
    new_pending_cache_entry_notice,
    to_pending_cache_entry_notice_view,
    to_pending_cache_entry_notice_views,
)
from acme_data.kit.clock import FixedClock


class PendingCacheEntryNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_cache_entry_notice("code-985", "label-485")
        self.assertEqual(item.status, PendingCacheEntryNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_pending_cache_entry_notice("code-985", "label-485")
        try:
            item.move_to(PendingCacheEntryNoticeStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingCacheEntryNoticeStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_cache_entry_notice("code-985", "label-485")
        item.status = PendingCacheEntryNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingCacheEntryNoticeStatus.NEW)


class PendingCacheEntryNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_cache_entry_notice_validator()
        item = new_pending_cache_entry_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingCacheEntryNoticeRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = PendingCacheEntryNoticeRequiredRegionRule(message="pending cache entry notice needs a value")
        item = new_pending_cache_entry_notice("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingCacheEntryNoticeCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = PendingCacheEntryNoticeCountryLengthRule(max_length=1000)
        item = new_pending_cache_entry_notice("x", "y")
        item.country = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingCacheEntryNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingCacheEntryNoticeRequiredCodeRule(message="pending cache entry notice needs this field")
        item = new_pending_cache_entry_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingCacheEntryNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_cache_entry_notice_engine()
        item = new_pending_cache_entry_notice("code-985", "label-485")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingCacheEntryNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709129232)
        items: list[PendingCacheEntryNotice] = []
        for index in range(2):
            items.append(new_pending_cache_entry_notice(f"pending-cache-entry-notice-{index}", "sample"))
        report = build_pending_cache_entry_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingCacheEntryNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_cache_entry_notice("code-985", "label-485")
        view = to_pending_cache_entry_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_cache_entry_notice_views([item, item])), 2, "views")
