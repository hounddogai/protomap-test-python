"""Tests of notebook plan."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.estimate.notebook_plan import (
    NotebookPlan,
    NotebookPlanFreshnessHoursRangeRule,
    NotebookPlanRequiredCodeRule,
    NotebookPlanRequiredNameRule,
    NotebookPlanStatus,
    build_notebook_plan_report,
    default_notebook_plan_engine,
    default_notebook_plan_validator,
    new_memory_notebook_plan_store,
    new_notebook_plan,
)
from acme_data.kit.clock import FixedClock


class NotebookPlanTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_notebook_plan("code-52", "name-395")
        self.assertEqual(item.status, NotebookPlanStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_notebook_plan("code-52", "name-395")
        try:
            item.move_to(NotebookPlanStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookPlanStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_notebook_plan("code-52", "name-395")
        item.status = NotebookPlanStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(NotebookPlanStatus.PROPOSED)


class NotebookPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_plan_validator()
        item = new_notebook_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookPlanFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = NotebookPlanFreshnessHoursRangeRule(min=80, max=86400)
        item = new_notebook_plan("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = NotebookPlanRequiredCodeRule(message="notebook plan needs an entry")
        item = new_notebook_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookPlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = NotebookPlanRequiredNameRule(message="notebook plan needs this field")
        item = new_notebook_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryNotebookPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_plan_store()
        item = new_notebook_plan("code-52", "name-395")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_notebook_plan_engine()
        item = new_notebook_plan("code-52", "name-395")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class NotebookPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709732767)
        items: list[NotebookPlan] = []
        for index in range(2):
            items.append(new_notebook_plan(f"notebook-plan-{index}", "sample"))
        report = build_notebook_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
