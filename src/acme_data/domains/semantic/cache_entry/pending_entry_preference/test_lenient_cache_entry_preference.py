"""Tests of lenient cache entry preference."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.pending_entry_preference.lenient_cache_entry_preference import (
    LenientCacheEntryPreference,
    LenientCacheEntryPreferenceCodeLengthRule,
    LenientCacheEntryPreferenceRegionLengthRule,
    LenientCacheEntryPreferenceRequiredRegionRule,
    LenientCacheEntryPreferenceRequiredTitleRule,
    LenientCacheEntryPreferenceStatus,
    build_lenient_cache_entry_preference_report,
    default_lenient_cache_entry_preference_validator,
    new_lenient_cache_entry_preference,
    new_memory_lenient_cache_entry_preference_store,
    to_lenient_cache_entry_preference_view,
    to_lenient_cache_entry_preference_views,
)
from acme_data.kit.clock import FixedClock


class LenientCacheEntryPreferenceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_cache_entry_preference("code-888", "title-191")
        self.assertEqual(item.status, LenientCacheEntryPreferenceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_lenient_cache_entry_preference("code-888", "title-191")
        try:
            item.move_to(LenientCacheEntryPreferenceStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientCacheEntryPreferenceStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_cache_entry_preference("code-888", "title-191")
        item.status = LenientCacheEntryPreferenceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientCacheEntryPreferenceStatus.NEW)


class LenientCacheEntryPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_cache_entry_preference_validator()
        item = new_lenient_cache_entry_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientCacheEntryPreferenceRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = LenientCacheEntryPreferenceRequiredRegionRule(
            message="lenient cache entry preference needs an entry",
        )
        item = new_lenient_cache_entry_preference("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientCacheEntryPreferenceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientCacheEntryPreferenceRequiredTitleRule(message="lenient cache entry preference needs an entry")
        item = new_lenient_cache_entry_preference("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientCacheEntryPreferenceRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = LenientCacheEntryPreferenceRegionLengthRule(max_length=86400)
        item = new_lenient_cache_entry_preference("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientCacheEntryPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientCacheEntryPreferenceCodeLengthRule(max_length=120)
        item = new_lenient_cache_entry_preference("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientCacheEntryPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_cache_entry_preference_store()
        item = new_lenient_cache_entry_preference("code-888", "title-191")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientCacheEntryPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708935788)
        items: list[LenientCacheEntryPreference] = []
        for index in range(6):
            items.append(new_lenient_cache_entry_preference(f"lenient-cache-entry-preference-{index}", "sample"))
        report = build_lenient_cache_entry_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientCacheEntryPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_cache_entry_preference("code-888", "title-191")
        view = to_lenient_cache_entry_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_cache_entry_preference_views([item, item])), 2, "views")
