"""Tests of tiered training run manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.run_manifest.tiered_training_run_manifest import (
    TieredTrainingRunManifest,
    TieredTrainingRunManifestStatus,
    build_tiered_training_run_manifest_report,
    new_memory_tiered_training_run_manifest_store,
    new_tiered_training_run_manifest,
    to_tiered_training_run_manifest_view,
    to_tiered_training_run_manifest_views,
)
from acme_data.kit.clock import FixedClock


class TieredTrainingRunManifestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_training_run_manifest("code-802", "name-173")
        self.assertEqual(item.status, TieredTrainingRunManifestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_tiered_training_run_manifest("code-802", "name-173")
        try:
            item.move_to(TieredTrainingRunManifestStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredTrainingRunManifestStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_training_run_manifest("code-802", "name-173")
        item.status = TieredTrainingRunManifestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredTrainingRunManifestStatus.OPEN)


class MemoryTieredTrainingRunManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_training_run_manifest_store()
        item = new_tiered_training_run_manifest("code-802", "name-173")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredTrainingRunManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701854251)
        items: list[TieredTrainingRunManifest] = []
        for index in range(2):
            items.append(new_tiered_training_run_manifest(f"tiered-training-run-manifest-{index}", "sample"))
        report = build_tiered_training_run_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredTrainingRunManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_training_run_manifest("code-802", "name-173")
        view = to_tiered_training_run_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_training_run_manifest_views([item, item])), 2, "views")
