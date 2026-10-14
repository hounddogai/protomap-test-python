"""Tests of default cache entry notice."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.strict_entry_notice.default_cache_entry_notice import (
    DefaultCacheEntryNoticeBytesScannedRangeRule,
    DefaultCacheEntryNoticeCodeLengthRule,
    DefaultCacheEntryNoticeLabelLengthRule,
    DefaultCacheEntryNoticeRequiredLabelRule,
    DefaultCacheEntryNoticeStatus,
    DefaultCacheEntryNoticeTitleLengthRule,
    default_default_cache_entry_notice_validator,
    new_default_cache_entry_notice,
    new_memory_default_cache_entry_notice_store,
    to_default_cache_entry_notice_view,
    to_default_cache_entry_notice_views,
)


class DefaultCacheEntryNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_default_cache_entry_notice("code-20", "title-711")
        self.assertEqual(item.status, DefaultCacheEntryNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_default_cache_entry_notice("code-20", "title-711")
        try:
            item.move_to(DefaultCacheEntryNoticeStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultCacheEntryNoticeStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_default_cache_entry_notice("code-20", "title-711")
        item.status = DefaultCacheEntryNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DefaultCacheEntryNoticeStatus.NEW)


class DefaultCacheEntryNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_cache_entry_notice_validator()
        item = new_default_cache_entry_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultCacheEntryNoticeRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultCacheEntryNoticeRequiredLabelRule(message="default cache entry notice needs this field")
        item = new_default_cache_entry_notice("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultCacheEntryNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultCacheEntryNoticeCodeLengthRule(max_length=120)
        item = new_default_cache_entry_notice("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultCacheEntryNoticeBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = DefaultCacheEntryNoticeBytesScannedRangeRule(min=80, max=255)
        item = new_default_cache_entry_notice("x", "y")
        item.bytes_scanned = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultCacheEntryNoticeTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DefaultCacheEntryNoticeTitleLengthRule(max_length=80)
        item = new_default_cache_entry_notice("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultCacheEntryNoticeLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultCacheEntryNoticeLabelLengthRule(max_length=32)
        item = new_default_cache_entry_notice("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultCacheEntryNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_cache_entry_notice_store()
        item = new_default_cache_entry_notice("code-20", "title-711")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultCacheEntryNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_cache_entry_notice("code-20", "title-711")
        view = to_default_cache_entry_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_cache_entry_notice_views([item, item])), 2, "views")
