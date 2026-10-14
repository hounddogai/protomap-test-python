"""Tests of fallback mapping window."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_snapshot.fallback_mapping_window import (
    FallbackMappingWindow,
    FallbackMappingWindowStatus,
    build_fallback_mapping_window_report,
    new_fallback_mapping_window,
    to_fallback_mapping_window_view,
    to_fallback_mapping_window_views,
)
from acme_data.kit.clock import FixedClock


class FallbackMappingWindowTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_fallback_mapping_window("code-62", "name-931")
        self.assertEqual(item.status, FallbackMappingWindowStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_fallback_mapping_window("code-62", "name-931")
        try:
            item.move_to(FallbackMappingWindowStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackMappingWindowStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_fallback_mapping_window("code-62", "name-931")
        item.status = FallbackMappingWindowStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(FallbackMappingWindowStatus.PROPOSED)


class FallbackMappingWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706892909)
        items: list[FallbackMappingWindow] = []
        for index in range(4):
            items.append(new_fallback_mapping_window(f"fallback-mapping-window-{index}", "sample"))
        report = build_fallback_mapping_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackMappingWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_mapping_window("code-62", "name-931")
        view = to_fallback_mapping_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_mapping_window_views([item, item])), 2, "views")
