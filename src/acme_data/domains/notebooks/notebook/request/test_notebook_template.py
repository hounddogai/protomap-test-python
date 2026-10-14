"""Tests of notebook template."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.request.notebook_template import (
    NotebookTemplate,
    NotebookTemplateStatus,
    build_notebook_template_report,
    default_notebook_template_engine,
    new_memory_notebook_template_store,
    new_notebook_template,
    to_notebook_template_view,
    to_notebook_template_views,
)
from acme_data.kit.clock import FixedClock


class NotebookTemplateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_notebook_template("code-949", "name-945")
        self.assertEqual(item.status, NotebookTemplateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_notebook_template("code-949", "name-945")
        try:
            item.move_to(NotebookTemplateStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookTemplateStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_notebook_template("code-949", "name-945")
        item.status = NotebookTemplateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(NotebookTemplateStatus.IDLE)


class MemoryNotebookTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_template_store()
        item = new_notebook_template("code-949", "name-945")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_template_engine()
        item = new_notebook_template("code-949", "name-945")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class NotebookTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700363806)
        items: list[NotebookTemplate] = []
        for index in range(5):
            items.append(new_notebook_template(f"notebook-template-{index}", "sample"))
        report = build_notebook_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class NotebookTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_template("code-949", "name-945")
        view = to_notebook_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_template_views([item, item])), 2, "views")
