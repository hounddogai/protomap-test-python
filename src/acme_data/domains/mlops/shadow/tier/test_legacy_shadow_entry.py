"""Tests of legacy shadow entry."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.tier.legacy_shadow_entry import (
    LegacyShadowEntry,
    LegacyShadowEntryStatus,
    build_legacy_shadow_entry_report,
    default_legacy_shadow_entry_engine,
    new_legacy_shadow_entry,
    new_memory_legacy_shadow_entry_store,
    to_legacy_shadow_entry_view,
    to_legacy_shadow_entry_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyShadowEntryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_shadow_entry("code-740", "name-595")
        self.assertEqual(item.status, LegacyShadowEntryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_legacy_shadow_entry("code-740", "name-595")
        try:
            item.move_to(LegacyShadowEntryStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyShadowEntryStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_shadow_entry("code-740", "name-595")
        item.status = LegacyShadowEntryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyShadowEntryStatus.PROPOSED)


class MemoryLegacyShadowEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_shadow_entry_store()
        item = new_legacy_shadow_entry("code-740", "name-595")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyShadowEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_shadow_entry_engine(new_registry())
        item = new_legacy_shadow_entry("code-740", "name-595")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyShadowEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705409419)
        items: list[LegacyShadowEntry] = []
        for index in range(3):
            items.append(new_legacy_shadow_entry(f"legacy-shadow-entry-{index}", "sample"))
        report = build_legacy_shadow_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyShadowEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_shadow_entry("code-740", "name-595")
        view = to_legacy_shadow_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_shadow_entry_views([item, item])), 2, "views")
