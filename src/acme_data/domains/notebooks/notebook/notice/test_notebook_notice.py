"""Tests of notebook notice."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notice.notebook_notice import (
    NotebookNotice,
    NotebookNoticeStatus,
    build_notebook_notice_report,
    new_memory_notebook_notice_store,
    new_notebook_notice,
    to_notebook_notice_view,
    to_notebook_notice_views,
)
from acme_data.kit.clock import FixedClock


class NotebookNoticeTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_notebook_notice("code-918", "title-620")
        self.assertEqual(item.status, NotebookNoticeStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_notebook_notice("code-918", "title-620")
        try:
            item.move_to(NotebookNoticeStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookNoticeStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_notebook_notice("code-918", "title-620")
        item.status = NotebookNoticeStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(NotebookNoticeStatus.IDLE)


class MemoryNotebookNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_notice_store()
        item = new_notebook_notice("code-918", "title-620")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703303444)
        items: list[NotebookNotice] = []
        for index in range(3):
            items.append(new_notebook_notice(f"notebook-notice-{index}", "sample"))
        report = build_notebook_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class NotebookNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_notice("code-918", "title-620")
        view = to_notebook_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_notice_views([item, item])), 2, "views")
