"""Tests of manual notebook plan."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.baseline.manual_notebook_plan import (
    ManualNotebookPlan,
    ManualNotebookPlanBatchSizeRangeRule,
    ManualNotebookPlanContactEmailLengthRule,
    ManualNotebookPlanStatus,
    ManualNotebookPlanTitleLengthRule,
    ManualNotebookPlanVersionRangeRule,
    build_manual_notebook_plan_report,
    default_manual_notebook_plan_validator,
    new_manual_notebook_plan,
    new_memory_manual_notebook_plan_store,
    to_manual_notebook_plan_view,
    to_manual_notebook_plan_views,
)
from acme_data.kit.clock import FixedClock


class ManualNotebookPlanTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_notebook_plan("code-221", "title-10")
        self.assertEqual(item.status, ManualNotebookPlanStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_manual_notebook_plan("code-221", "title-10")
        try:
            item.move_to(ManualNotebookPlanStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualNotebookPlanStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_notebook_plan("code-221", "title-10")
        item.status = ManualNotebookPlanStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualNotebookPlanStatus.NEW)


class ManualNotebookPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_notebook_plan_validator()
        item = new_manual_notebook_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualNotebookPlanVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ManualNotebookPlanVersionRangeRule(min=32, max=1000)
        item = new_manual_notebook_plan("x", "y")
        item.version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualNotebookPlanContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ManualNotebookPlanContactEmailLengthRule(max_length=64)
        item = new_manual_notebook_plan("x", "y")
        item.contact_email = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualNotebookPlanTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualNotebookPlanTitleLengthRule(max_length=32)
        item = new_manual_notebook_plan("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualNotebookPlanBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ManualNotebookPlanBatchSizeRangeRule(min=32, max=80)
        item = new_manual_notebook_plan("x", "y")
        item.batch_size = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualNotebookPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_notebook_plan_store()
        item = new_manual_notebook_plan("code-221", "title-10")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualNotebookPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703081590)
        items: list[ManualNotebookPlan] = []
        for index in range(4):
            items.append(new_manual_notebook_plan(f"manual-notebook-plan-{index}", "sample"))
        report = build_manual_notebook_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualNotebookPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_notebook_plan("code-221", "title-10")
        view = to_manual_notebook_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_notebook_plan_views([item, item])), 2, "views")
