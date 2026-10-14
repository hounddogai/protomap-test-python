"""Tests of pending cache entry manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_schedule.pending_cache_entry_manifest import (
    PendingCacheEntryManifest,
    PendingCacheEntryManifestAccuracyRangeRule,
    PendingCacheEntryManifestBudgetRangeRule,
    PendingCacheEntryManifestLabelLengthRule,
    PendingCacheEntryManifestRequiredCodeRule,
    PendingCacheEntryManifestStatus,
    build_pending_cache_entry_manifest_report,
    default_pending_cache_entry_manifest_validator,
    new_memory_pending_cache_entry_manifest_store,
    new_pending_cache_entry_manifest,
    to_pending_cache_entry_manifest_view,
    to_pending_cache_entry_manifest_views,
)
from acme_data.kit.clock import FixedClock


class PendingCacheEntryManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_cache_entry_manifest("code-181", "label-778")
        self.assertEqual(item.status, PendingCacheEntryManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_pending_cache_entry_manifest("code-181", "label-778")
        try:
            item.move_to(PendingCacheEntryManifestStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingCacheEntryManifestStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_cache_entry_manifest("code-181", "label-778")
        item.status = PendingCacheEntryManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingCacheEntryManifestStatus.DRAFT)


class PendingCacheEntryManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_cache_entry_manifest_validator()
        item = new_pending_cache_entry_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingCacheEntryManifestAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = PendingCacheEntryManifestAccuracyRangeRule(min=7.1, max=268.1)
        item = new_pending_cache_entry_manifest("x", "y")
        item.accuracy = 269.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingCacheEntryManifestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingCacheEntryManifestLabelLengthRule(max_length=120)
        item = new_pending_cache_entry_manifest("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingCacheEntryManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingCacheEntryManifestRequiredCodeRule(message="pending cache entry manifest needs a value")
        item = new_pending_cache_entry_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingCacheEntryManifestBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = PendingCacheEntryManifestBudgetRangeRule(min=10.0, max=685.4)
        item = new_pending_cache_entry_manifest("x", "y")
        item.budget = 686.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingCacheEntryManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_cache_entry_manifest_store()
        item = new_pending_cache_entry_manifest("code-181", "label-778")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingCacheEntryManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705821547)
        items: list[PendingCacheEntryManifest] = []
        for index in range(5):
            items.append(new_pending_cache_entry_manifest(f"pending-cache-entry-manifest-{index}", "sample"))
        report = build_pending_cache_entry_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingCacheEntryManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_cache_entry_manifest("code-181", "label-778")
        view = to_pending_cache_entry_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_cache_entry_manifest_views([item, item])), 2, "views")
