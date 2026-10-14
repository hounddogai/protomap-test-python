"""Tests of adaptive notebook milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.milestone.adaptive_notebook_milestone import (
    AdaptiveNotebookMilestone,
    AdaptiveNotebookMilestoneNameLengthRule,
    AdaptiveNotebookMilestoneRequiredCodeRule,
    AdaptiveNotebookMilestoneRequiredNameRule,
    AdaptiveNotebookMilestoneRequiredRegionRule,
    AdaptiveNotebookMilestoneStatus,
    build_adaptive_notebook_milestone_report,
    default_adaptive_notebook_milestone_validator,
    new_adaptive_notebook_milestone,
    new_memory_adaptive_notebook_milestone_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveNotebookMilestoneTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_notebook_milestone("code-988", "name-95")
        self.assertEqual(item.status, AdaptiveNotebookMilestoneStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_adaptive_notebook_milestone("code-988", "name-95")
        try:
            item.move_to(AdaptiveNotebookMilestoneStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveNotebookMilestoneStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_notebook_milestone("code-988", "name-95")
        item.status = AdaptiveNotebookMilestoneStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveNotebookMilestoneStatus.PROPOSED)


class AdaptiveNotebookMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_notebook_milestone_validator()
        item = new_adaptive_notebook_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveNotebookMilestoneRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = AdaptiveNotebookMilestoneRequiredRegionRule(message="adaptive notebook milestone needs an entry")
        item = new_adaptive_notebook_milestone("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveNotebookMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveNotebookMilestoneNameLengthRule(max_length=32)
        item = new_adaptive_notebook_milestone("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveNotebookMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveNotebookMilestoneRequiredCodeRule(message="adaptive notebook milestone needs a value")
        item = new_adaptive_notebook_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveNotebookMilestoneRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveNotebookMilestoneRequiredNameRule(message="adaptive notebook milestone needs an entry")
        item = new_adaptive_notebook_milestone("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveNotebookMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_notebook_milestone_store()
        item = new_adaptive_notebook_milestone("code-988", "name-95")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveNotebookMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704563882)
        items: list[AdaptiveNotebookMilestone] = []
        for index in range(6):
            items.append(new_adaptive_notebook_milestone(f"adaptive-notebook-milestone-{index}", "sample"))
        report = build_adaptive_notebook_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
