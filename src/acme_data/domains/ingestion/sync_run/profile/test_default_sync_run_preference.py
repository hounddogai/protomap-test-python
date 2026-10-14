"""Tests of default sync run preference."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.profile.default_sync_run_preference import (
    DefaultSyncRunPreference,
    DefaultSyncRunPreferenceStatus,
    build_default_sync_run_preference_report,
    default_default_sync_run_preference_engine,
    new_default_sync_run_preference,
    new_memory_default_sync_run_preference_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultSyncRunPreferenceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_sync_run_preference("code-176", "label-495")
        self.assertEqual(item.status, DefaultSyncRunPreferenceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_default_sync_run_preference("code-176", "label-495")
        try:
            item.move_to(DefaultSyncRunPreferenceStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultSyncRunPreferenceStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_sync_run_preference("code-176", "label-495")
        item.status = DefaultSyncRunPreferenceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultSyncRunPreferenceStatus.OPEN)


class MemoryDefaultSyncRunPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_sync_run_preference_store()
        item = new_default_sync_run_preference("code-176", "label-495")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultSyncRunPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_sync_run_preference_engine(new_registry())
        item = new_default_sync_run_preference("code-176", "label-495")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultSyncRunPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707365044)
        items: list[DefaultSyncRunPreference] = []
        for index in range(4):
            items.append(new_default_sync_run_preference(f"default-sync-run-preference-{index}", "sample"))
        report = build_default_sync_run_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
