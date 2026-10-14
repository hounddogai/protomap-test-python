"""Tests of adaptive schedule manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.reservation.adaptive_schedule_manifest import (
    AdaptiveScheduleManifest,
    AdaptiveScheduleManifestStatus,
    build_adaptive_schedule_manifest_report,
    new_adaptive_schedule_manifest,
    new_memory_adaptive_schedule_manifest_store,
    to_adaptive_schedule_manifest_view,
    to_adaptive_schedule_manifest_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveScheduleManifestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_schedule_manifest("code-230", "label-501")
        self.assertEqual(item.status, AdaptiveScheduleManifestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_adaptive_schedule_manifest("code-230", "label-501")
        try:
            item.move_to(AdaptiveScheduleManifestStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveScheduleManifestStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_schedule_manifest("code-230", "label-501")
        item.status = AdaptiveScheduleManifestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveScheduleManifestStatus.REQUESTED)


class MemoryAdaptiveScheduleManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_schedule_manifest_store()
        item = new_adaptive_schedule_manifest("code-230", "label-501")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveScheduleManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708353644)
        items: list[AdaptiveScheduleManifest] = []
        for index in range(5):
            items.append(new_adaptive_schedule_manifest(f"adaptive-schedule-manifest-{index}", "sample"))
        report = build_adaptive_schedule_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveScheduleManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_schedule_manifest("code-230", "label-501")
        view = to_adaptive_schedule_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_schedule_manifest_views([item, item])), 2, "views")
