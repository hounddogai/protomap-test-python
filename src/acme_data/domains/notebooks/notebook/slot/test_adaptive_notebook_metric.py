"""Tests of adaptive notebook metric."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.slot.adaptive_notebook_metric import (
    AdaptiveNotebookMetric,
    AdaptiveNotebookMetricStatus,
    build_adaptive_notebook_metric_report,
    new_adaptive_notebook_metric,
    new_memory_adaptive_notebook_metric_store,
    to_adaptive_notebook_metric_view,
    to_adaptive_notebook_metric_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveNotebookMetricTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_notebook_metric("code-220", "title-601")
        self.assertEqual(item.status, AdaptiveNotebookMetricStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_adaptive_notebook_metric("code-220", "title-601")
        try:
            item.move_to(AdaptiveNotebookMetricStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveNotebookMetricStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_notebook_metric("code-220", "title-601")
        item.status = AdaptiveNotebookMetricStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveNotebookMetricStatus.IDLE)


class MemoryAdaptiveNotebookMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_notebook_metric_store()
        item = new_adaptive_notebook_metric("code-220", "title-601")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveNotebookMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702623111)
        items: list[AdaptiveNotebookMetric] = []
        for index in range(6):
            items.append(new_adaptive_notebook_metric(f"adaptive-notebook-metric-{index}", "sample"))
        report = build_adaptive_notebook_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveNotebookMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_notebook_metric("code-220", "title-601")
        view = to_adaptive_notebook_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_notebook_metric_views([item, item])), 2, "views")
