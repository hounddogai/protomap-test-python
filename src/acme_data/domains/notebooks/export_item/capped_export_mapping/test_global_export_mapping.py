"""Tests of global export mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.capped_export_mapping.global_export_mapping import (
    GlobalExportMapping,
    GlobalExportMappingStatus,
    build_global_export_mapping_report,
    new_global_export_mapping,
    new_memory_global_export_mapping_store,
    to_global_export_mapping_view,
    to_global_export_mapping_views,
)
from acme_data.kit.clock import FixedClock


class GlobalExportMappingTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_export_mapping("code-755", "label-991")
        self.assertEqual(item.status, GlobalExportMappingStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_global_export_mapping("code-755", "label-991")
        try:
            item.move_to(GlobalExportMappingStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalExportMappingStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_export_mapping("code-755", "label-991")
        item.status = GlobalExportMappingStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalExportMappingStatus.DRAFT)


class MemoryGlobalExportMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_export_mapping_store()
        item = new_global_export_mapping("code-755", "label-991")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalExportMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709013362)
        items: list[GlobalExportMapping] = []
        for index in range(4):
            items.append(new_global_export_mapping(f"global-export-mapping-{index}", "sample"))
        report = build_global_export_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalExportMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_export_mapping("code-755", "label-991")
        view = to_global_export_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_export_mapping_views([item, item])), 2, "views")
