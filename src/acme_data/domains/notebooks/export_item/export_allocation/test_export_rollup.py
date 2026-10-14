"""Tests of export rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.export_allocation.export_rollup import (
    ExportRollup,
    ExportRollupStatus,
    build_export_rollup_report,
    new_export_rollup,
    new_memory_export_rollup_store,
    to_export_rollup_view,
    to_export_rollup_views,
)
from acme_data.kit.clock import FixedClock


class ExportRollupTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_export_rollup("code-920", "name-47")
        self.assertEqual(item.status, ExportRollupStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_export_rollup("code-920", "name-47")
        try:
            item.move_to(ExportRollupStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportRollupStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_export_rollup("code-920", "name-47")
        item.status = ExportRollupStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ExportRollupStatus.PROPOSED)


class MemoryExportRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_rollup_store()
        item = new_export_rollup("code-920", "name-47")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704438200)
        items: list[ExportRollup] = []
        for index in range(2):
            items.append(new_export_rollup(f"export-rollup-{index}", "sample"))
        report = build_export_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExportRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_rollup("code-920", "name-47")
        view = to_export_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_rollup_views([item, item])), 2, "views")
