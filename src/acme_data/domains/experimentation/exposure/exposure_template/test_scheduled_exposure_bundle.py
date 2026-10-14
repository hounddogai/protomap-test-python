"""Tests of scheduled exposure bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.exposure_template.scheduled_exposure_bundle import (
    ScheduledExposureBundle,
    ScheduledExposureBundleStatus,
    build_scheduled_exposure_bundle_report,
    new_memory_scheduled_exposure_bundle_store,
    new_scheduled_exposure_bundle,
    to_scheduled_exposure_bundle_view,
    to_scheduled_exposure_bundle_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledExposureBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_exposure_bundle("code-672", "title-777")
        self.assertEqual(item.status, ScheduledExposureBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_scheduled_exposure_bundle("code-672", "title-777")
        try:
            item.move_to(ScheduledExposureBundleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledExposureBundleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_exposure_bundle("code-672", "title-777")
        item.status = ScheduledExposureBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledExposureBundleStatus.CREATED)


class MemoryScheduledExposureBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_exposure_bundle_store()
        item = new_scheduled_exposure_bundle("code-672", "title-777")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledExposureBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709885344)
        items: list[ScheduledExposureBundle] = []
        for index in range(2):
            items.append(new_scheduled_exposure_bundle(f"scheduled-exposure-bundle-{index}", "sample"))
        report = build_scheduled_exposure_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledExposureBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_exposure_bundle("code-672", "title-777")
        view = to_scheduled_exposure_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_exposure_bundle_views([item, item])), 2, "views")
