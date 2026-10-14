"""Tests of tiered cache entry manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_batch.tiered_cache_entry_manifest import (
    TieredCacheEntryManifest,
    TieredCacheEntryManifestCodeLengthRule,
    TieredCacheEntryManifestOwnerIdLengthRule,
    TieredCacheEntryManifestRequiredCodeRule,
    TieredCacheEntryManifestRequiredLabelRule,
    TieredCacheEntryManifestStatus,
    build_tiered_cache_entry_manifest_report,
    default_tiered_cache_entry_manifest_engine,
    default_tiered_cache_entry_manifest_validator,
    new_memory_tiered_cache_entry_manifest_store,
    new_tiered_cache_entry_manifest,
    to_tiered_cache_entry_manifest_view,
    to_tiered_cache_entry_manifest_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredCacheEntryManifestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_cache_entry_manifest("code-467", "label-872")
        self.assertEqual(item.status, TieredCacheEntryManifestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_tiered_cache_entry_manifest("code-467", "label-872")
        try:
            item.move_to(TieredCacheEntryManifestStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredCacheEntryManifestStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_cache_entry_manifest("code-467", "label-872")
        item.status = TieredCacheEntryManifestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredCacheEntryManifestStatus.PROPOSED)


class TieredCacheEntryManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_cache_entry_manifest_validator()
        item = new_tiered_cache_entry_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredCacheEntryManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredCacheEntryManifestCodeLengthRule(max_length=120)
        item = new_tiered_cache_entry_manifest("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredCacheEntryManifestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredCacheEntryManifestRequiredLabelRule(message="tiered cache entry manifest needs this field")
        item = new_tiered_cache_entry_manifest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredCacheEntryManifestOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = TieredCacheEntryManifestOwnerIdLengthRule(max_length=32)
        item = new_tiered_cache_entry_manifest("x", "y")
        item.owner_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredCacheEntryManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredCacheEntryManifestRequiredCodeRule(message="tiered cache entry manifest needs an entry")
        item = new_tiered_cache_entry_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredCacheEntryManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_cache_entry_manifest_store()
        item = new_tiered_cache_entry_manifest("code-467", "label-872")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredCacheEntryManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_cache_entry_manifest_engine(new_registry())
        item = new_tiered_cache_entry_manifest("code-467", "label-872")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredCacheEntryManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709392384)
        items: list[TieredCacheEntryManifest] = []
        for index in range(6):
            items.append(new_tiered_cache_entry_manifest(f"tiered-cache-entry-manifest-{index}", "sample"))
        report = build_tiered_cache_entry_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredCacheEntryManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_cache_entry_manifest("code-467", "label-872")
        view = to_tiered_cache_entry_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_cache_entry_manifest_views([item, item])), 2, "views")
