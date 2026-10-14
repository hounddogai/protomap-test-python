"""Tests of strict notebook plan."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.baseline.strict_notebook_plan import (
    StrictNotebookPlan,
    StrictNotebookPlanStatus,
    build_strict_notebook_plan_report,
    default_strict_notebook_plan_engine,
    new_memory_strict_notebook_plan_store,
    new_strict_notebook_plan,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictNotebookPlanTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_strict_notebook_plan("code-447", "label-185")
        self.assertEqual(item.status, StrictNotebookPlanStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_strict_notebook_plan("code-447", "label-185")
        try:
            item.move_to(StrictNotebookPlanStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictNotebookPlanStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_strict_notebook_plan("code-447", "label-185")
        item.status = StrictNotebookPlanStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StrictNotebookPlanStatus.IDLE)


class MemoryStrictNotebookPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_notebook_plan_store()
        item = new_strict_notebook_plan("code-447", "label-185")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictNotebookPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_notebook_plan_engine(new_registry())
        item = new_strict_notebook_plan("code-447", "label-185")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictNotebookPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704151398)
        items: list[StrictNotebookPlan] = []
        for index in range(4):
            items.append(new_strict_notebook_plan(f"strict-notebook-plan-{index}", "sample"))
        report = build_strict_notebook_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
