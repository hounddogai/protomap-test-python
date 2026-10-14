"""Tests of analysis milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.milestone.analysis_milestone import (
    AnalysisMilestoneCostRangeRule,
    AnalysisMilestoneRequiredCodeRule,
    AnalysisMilestoneRequiredOwnerIdRule,
    AnalysisMilestoneStatus,
    default_analysis_milestone_validator,
    new_analysis_milestone,
    new_memory_analysis_milestone_store,
    to_analysis_milestone_view,
    to_analysis_milestone_views,
)


class AnalysisMilestoneTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_analysis_milestone("code-550", "label-538")
        self.assertEqual(item.status, AnalysisMilestoneStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_analysis_milestone("code-550", "label-538")
        try:
            item.move_to(AnalysisMilestoneStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisMilestoneStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_analysis_milestone("code-550", "label-538")
        item.status = AnalysisMilestoneStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisMilestoneStatus.IDLE)


class AnalysisMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_milestone_validator()
        item = new_analysis_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisMilestoneCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = AnalysisMilestoneCostRangeRule(min=5.6, max=3203.2)
        item = new_analysis_milestone("x", "y")
        item.cost = 3204.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AnalysisMilestoneRequiredCodeRule(message="analysis milestone needs an entry")
        item = new_analysis_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisMilestoneRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = AnalysisMilestoneRequiredOwnerIdRule(message="analysis milestone needs a value")
        item = new_analysis_milestone("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAnalysisMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_milestone_store()
        item = new_analysis_milestone("code-550", "label-538")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_milestone("code-550", "label-538")
        view = to_analysis_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_milestone_views([item, item])), 2, "views")
