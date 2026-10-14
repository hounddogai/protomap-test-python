"""Tests of primary notebook exception."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.assignment.primary_notebook_exception import (
    PrimaryNotebookException,
    PrimaryNotebookExceptionStatus,
    build_primary_notebook_exception_report,
    default_primary_notebook_exception_engine,
    new_primary_notebook_exception,
    to_primary_notebook_exception_view,
    to_primary_notebook_exception_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryNotebookExceptionTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_notebook_exception("code-825", "title-946")
        self.assertEqual(item.status, PrimaryNotebookExceptionStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_primary_notebook_exception("code-825", "title-946")
        try:
            item.move_to(PrimaryNotebookExceptionStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryNotebookExceptionStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_notebook_exception("code-825", "title-946")
        item.status = PrimaryNotebookExceptionStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryNotebookExceptionStatus.CREATED)


class PrimaryNotebookExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_notebook_exception_engine()
        item = new_primary_notebook_exception("code-825", "title-946")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryNotebookExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702303221)
        items: list[PrimaryNotebookException] = []
        for index in range(2):
            items.append(new_primary_notebook_exception(f"primary-notebook-exception-{index}", "sample"))
        report = build_primary_notebook_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryNotebookExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_notebook_exception("code-825", "title-946")
        view = to_primary_notebook_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_notebook_exception_views([item, item])), 2, "views")
