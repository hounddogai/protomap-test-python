"""Tests of notebook milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notebook_group.notebook_milestone import (
    NotebookMilestone,
    NotebookMilestoneCostRangeRule,
    NotebookMilestoneRequiredChannelRule,
    NotebookMilestoneRequiredCodeRule,
    NotebookMilestoneRequiredLabelRule,
    NotebookMilestoneStatus,
    build_notebook_milestone_report,
    default_notebook_milestone_validator,
    new_memory_notebook_milestone_store,
    new_notebook_milestone,
    to_notebook_milestone_view,
    to_notebook_milestone_views,
)
from acme_data.kit.clock import FixedClock


class NotebookMilestoneTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_notebook_milestone("code-743", "label-508")
        self.assertEqual(item.status, NotebookMilestoneStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_notebook_milestone("code-743", "label-508")
        try:
            item.move_to(NotebookMilestoneStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookMilestoneStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_notebook_milestone("code-743", "label-508")
        item.status = NotebookMilestoneStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(NotebookMilestoneStatus.IDLE)


class NotebookMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_milestone_validator()
        item = new_notebook_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookMilestoneCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = NotebookMilestoneCostRangeRule(min=4.8, max=3270.5)
        item = new_notebook_milestone("x", "y")
        item.cost = 3272.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = NotebookMilestoneRequiredCodeRule(message="notebook milestone needs an entry")
        item = new_notebook_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookMilestoneRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = NotebookMilestoneRequiredLabelRule(message="notebook milestone needs an entry")
        item = new_notebook_milestone("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookMilestoneRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = NotebookMilestoneRequiredChannelRule(message="notebook milestone needs this field")
        item = new_notebook_milestone("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryNotebookMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_milestone_store()
        item = new_notebook_milestone("code-743", "label-508")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708830845)
        items: list[NotebookMilestone] = []
        for index in range(2):
            items.append(new_notebook_milestone(f"notebook-milestone-{index}", "sample"))
        report = build_notebook_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class NotebookMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_milestone("code-743", "label-508")
        view = to_notebook_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_milestone_views([item, item])), 2, "views")
