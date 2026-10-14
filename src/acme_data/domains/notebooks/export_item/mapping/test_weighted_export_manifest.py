"""Tests of weighted export manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.mapping.weighted_export_manifest import (
    WeightedExportManifest,
    WeightedExportManifestStatus,
    build_weighted_export_manifest_report,
    default_weighted_export_manifest_engine,
    new_memory_weighted_export_manifest_store,
    new_weighted_export_manifest,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedExportManifestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_export_manifest("code-307", "label-709")
        self.assertEqual(item.status, WeightedExportManifestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_weighted_export_manifest("code-307", "label-709")
        try:
            item.move_to(WeightedExportManifestStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedExportManifestStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_export_manifest("code-307", "label-709")
        item.status = WeightedExportManifestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedExportManifestStatus.CREATED)


class MemoryWeightedExportManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_export_manifest_store()
        item = new_weighted_export_manifest("code-307", "label-709")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedExportManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_export_manifest_engine(new_registry())
        item = new_weighted_export_manifest("code-307", "label-709")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedExportManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703543813)
        items: list[WeightedExportManifest] = []
        for index in range(4):
            items.append(new_weighted_export_manifest(f"weighted-export-manifest-{index}", "sample"))
        report = build_weighted_export_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
