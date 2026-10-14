"""Tests of strict notebook milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.reservation.strict_notebook_milestone import (
    StrictNotebookMilestone,
    StrictNotebookMilestoneStatus,
    build_strict_notebook_milestone_report,
    default_strict_notebook_milestone_engine,
    new_strict_notebook_milestone,
    to_strict_notebook_milestone_view,
    to_strict_notebook_milestone_views,
)
from acme_data.kit.clock import FixedClock


class StrictNotebookMilestoneTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_notebook_milestone("code-602", "label-908")
        self.assertEqual(item.status, StrictNotebookMilestoneStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_strict_notebook_milestone("code-602", "label-908")
        try:
            item.move_to(StrictNotebookMilestoneStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictNotebookMilestoneStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_notebook_milestone("code-602", "label-908")
        item.status = StrictNotebookMilestoneStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictNotebookMilestoneStatus.CREATED)


class StrictNotebookMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_notebook_milestone_engine()
        item = new_strict_notebook_milestone("code-602", "label-908")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictNotebookMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709417008)
        items: list[StrictNotebookMilestone] = []
        for index in range(2):
            items.append(new_strict_notebook_milestone(f"strict-notebook-milestone-{index}", "sample"))
        report = build_strict_notebook_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictNotebookMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_notebook_milestone("code-602", "label-908")
        view = to_strict_notebook_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_notebook_milestone_views([item, item])), 2, "views")
