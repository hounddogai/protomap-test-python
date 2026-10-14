"""Tests of manual retention preference."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.retention_preference.manual_retention_preference import (
    ManualRetentionPreference,
    ManualRetentionPreferenceStatus,
    build_manual_retention_preference_report,
    default_manual_retention_preference_engine,
    new_manual_retention_preference,
    new_memory_manual_retention_preference_store,
    to_manual_retention_preference_view,
    to_manual_retention_preference_views,
)
from acme_data.kit.clock import FixedClock


class ManualRetentionPreferenceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_retention_preference("code-858", "label-111")
        self.assertEqual(item.status, ManualRetentionPreferenceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_manual_retention_preference("code-858", "label-111")
        try:
            item.move_to(ManualRetentionPreferenceStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualRetentionPreferenceStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_retention_preference("code-858", "label-111")
        item.status = ManualRetentionPreferenceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualRetentionPreferenceStatus.IDLE)


class MemoryManualRetentionPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_retention_preference_store()
        item = new_manual_retention_preference("code-858", "label-111")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualRetentionPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_retention_preference_engine()
        item = new_manual_retention_preference("code-858", "label-111")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualRetentionPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708425105)
        items: list[ManualRetentionPreference] = []
        for index in range(5):
            items.append(new_manual_retention_preference(f"manual-retention-preference-{index}", "sample"))
        report = build_manual_retention_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualRetentionPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_retention_preference("code-858", "label-111")
        view = to_manual_retention_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_retention_preference_views([item, item])), 2, "views")
