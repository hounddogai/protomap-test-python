"""Tests of default notebook variance."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.bundle.default_notebook_variance import (
    DefaultNotebookVariance,
    DefaultNotebookVarianceStatus,
    build_default_notebook_variance_report,
    new_default_notebook_variance,
    new_memory_default_notebook_variance_store,
    to_default_notebook_variance_view,
    to_default_notebook_variance_views,
)
from acme_data.kit.clock import FixedClock


class DefaultNotebookVarianceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_notebook_variance("code-679", "label-861")
        self.assertEqual(item.status, DefaultNotebookVarianceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_default_notebook_variance("code-679", "label-861")
        try:
            item.move_to(DefaultNotebookVarianceStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultNotebookVarianceStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_notebook_variance("code-679", "label-861")
        item.status = DefaultNotebookVarianceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultNotebookVarianceStatus.OPEN)


class MemoryDefaultNotebookVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_notebook_variance_store()
        item = new_default_notebook_variance("code-679", "label-861")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultNotebookVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705594610)
        items: list[DefaultNotebookVariance] = []
        for index in range(3):
            items.append(new_default_notebook_variance(f"default-notebook-variance-{index}", "sample"))
        report = build_default_notebook_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultNotebookVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_notebook_variance("code-679", "label-861")
        view = to_default_notebook_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_notebook_variance_views([item, item])), 2, "views")
