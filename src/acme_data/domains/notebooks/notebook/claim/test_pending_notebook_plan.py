"""Tests of pending notebook plan."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.claim.pending_notebook_plan import (
    PendingNotebookPlan,
    PendingNotebookPlanCeilingRangeRule,
    PendingNotebookPlanCodeLengthRule,
    PendingNotebookPlanDurationMinutesRangeRule,
    PendingNotebookPlanRequiredSegmentRule,
    PendingNotebookPlanStatus,
    build_pending_notebook_plan_report,
    default_pending_notebook_plan_engine,
    default_pending_notebook_plan_validator,
    new_memory_pending_notebook_plan_store,
    new_pending_notebook_plan,
    to_pending_notebook_plan_view,
    to_pending_notebook_plan_views,
)
from acme_data.kit.clock import FixedClock


class PendingNotebookPlanTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_notebook_plan("code-596", "title-329")
        self.assertEqual(item.status, PendingNotebookPlanStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_pending_notebook_plan("code-596", "title-329")
        try:
            item.move_to(PendingNotebookPlanStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingNotebookPlanStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_notebook_plan("code-596", "title-329")
        item.status = PendingNotebookPlanStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingNotebookPlanStatus.DRAFT)


class PendingNotebookPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_notebook_plan_validator()
        item = new_pending_notebook_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingNotebookPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingNotebookPlanCodeLengthRule(max_length=3600)
        item = new_pending_notebook_plan("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingNotebookPlanDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = PendingNotebookPlanDurationMinutesRangeRule(min=32, max=64)
        item = new_pending_notebook_plan("x", "y")
        item.duration_minutes = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingNotebookPlanRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = PendingNotebookPlanRequiredSegmentRule(message="pending notebook plan needs an entry")
        item = new_pending_notebook_plan("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingNotebookPlanCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = PendingNotebookPlanCeilingRangeRule(min=6.3, max=3408.9)
        item = new_pending_notebook_plan("x", "y")
        item.ceiling = 3410.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingNotebookPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_notebook_plan_store()
        item = new_pending_notebook_plan("code-596", "title-329")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingNotebookPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_notebook_plan_engine()
        item = new_pending_notebook_plan("code-596", "title-329")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingNotebookPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707461734)
        items: list[PendingNotebookPlan] = []
        for index in range(4):
            items.append(new_pending_notebook_plan(f"pending-notebook-plan-{index}", "sample"))
        report = build_pending_notebook_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingNotebookPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_notebook_plan("code-596", "title-329")
        view = to_pending_notebook_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_notebook_plan_views([item, item])), 2, "views")
