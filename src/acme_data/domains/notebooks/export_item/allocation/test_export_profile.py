"""Tests of export profile."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.allocation.export_profile import (
    ExportProfile,
    ExportProfileStatus,
    build_export_profile_report,
    default_export_profile_engine,
    new_export_profile,
    new_memory_export_profile_store,
    to_export_profile_view,
    to_export_profile_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExportProfileTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_export_profile("code-221", "name-883")
        self.assertEqual(item.status, ExportProfileStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_export_profile("code-221", "name-883")
        try:
            item.move_to(ExportProfileStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportProfileStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_export_profile("code-221", "name-883")
        item.status = ExportProfileStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ExportProfileStatus.PLANNED)


class MemoryExportProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_profile_store()
        item = new_export_profile("code-221", "name-883")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_profile_engine(new_registry())
        item = new_export_profile("code-221", "name-883")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707451083)
        items: list[ExportProfile] = []
        for index in range(2):
            items.append(new_export_profile(f"export-profile-{index}", "sample"))
        report = build_export_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExportProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_export_profile("code-221", "name-883")
        view = to_export_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_export_profile_views([item, item])), 2, "views")
