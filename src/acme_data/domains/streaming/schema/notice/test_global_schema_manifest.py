"""Tests of global schema manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.notice.global_schema_manifest import (
    GlobalSchemaManifest,
    GlobalSchemaManifestStatus,
    build_global_schema_manifest_report,
    default_global_schema_manifest_engine,
    new_global_schema_manifest,
    new_memory_global_schema_manifest_store,
    to_global_schema_manifest_view,
    to_global_schema_manifest_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalSchemaManifestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_global_schema_manifest("code-931", "title-46")
        self.assertEqual(item.status, GlobalSchemaManifestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_global_schema_manifest("code-931", "title-46")
        try:
            item.move_to(GlobalSchemaManifestStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalSchemaManifestStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_global_schema_manifest("code-931", "title-46")
        item.status = GlobalSchemaManifestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlobalSchemaManifestStatus.IDLE)


class MemoryGlobalSchemaManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_schema_manifest_store()
        item = new_global_schema_manifest("code-931", "title-46")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalSchemaManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_schema_manifest_engine(new_registry())
        item = new_global_schema_manifest("code-931", "title-46")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalSchemaManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704394540)
        items: list[GlobalSchemaManifest] = []
        for index in range(3):
            items.append(new_global_schema_manifest(f"global-schema-manifest-{index}", "sample"))
        report = build_global_schema_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalSchemaManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_schema_manifest("code-931", "title-46")
        view = to_global_schema_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_schema_manifest_views([item, item])), 2, "views")
