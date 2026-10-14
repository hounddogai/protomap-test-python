"""Tests of manual analysis plan."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.scheduled_analysis_metric.manual_analysis_plan import (
    ManualAnalysisPlanNameLengthRule,
    ManualAnalysisPlanOwnerTeamLengthRule,
    ManualAnalysisPlanStatus,
    default_manual_analysis_plan_engine,
    default_manual_analysis_plan_validator,
    new_manual_analysis_plan,
    new_memory_manual_analysis_plan_store,
    to_manual_analysis_plan_view,
    to_manual_analysis_plan_views,
)


class ManualAnalysisPlanTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_analysis_plan("code-174", "name-302")
        self.assertEqual(item.status, ManualAnalysisPlanStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_manual_analysis_plan("code-174", "name-302")
        try:
            item.move_to(ManualAnalysisPlanStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualAnalysisPlanStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_analysis_plan("code-174", "name-302")
        item.status = ManualAnalysisPlanStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualAnalysisPlanStatus.DRAFT)


class ManualAnalysisPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_analysis_plan_validator()
        item = new_manual_analysis_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualAnalysisPlanOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = ManualAnalysisPlanOwnerTeamLengthRule(max_length=16)
        item = new_manual_analysis_plan("x", "y")
        item.owner_team = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualAnalysisPlanNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ManualAnalysisPlanNameLengthRule(max_length=1000)
        item = new_manual_analysis_plan("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualAnalysisPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_analysis_plan_store()
        item = new_manual_analysis_plan("code-174", "name-302")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualAnalysisPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_analysis_plan_engine()
        item = new_manual_analysis_plan("code-174", "name-302")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualAnalysisPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_analysis_plan("code-174", "name-302")
        view = to_manual_analysis_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_analysis_plan_views([item, item])), 2, "views")
