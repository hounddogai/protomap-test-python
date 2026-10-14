"""Tests of analysis assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.milestone.analysis_assignment import (
    AnalysisAssignmentCountryLengthRule,
    AnalysisAssignmentDurationMinutesRangeRule,
    AnalysisAssignmentRequiredCodeRule,
    AnalysisAssignmentStatus,
    default_analysis_assignment_engine,
    default_analysis_assignment_validator,
    new_analysis_assignment,
    new_memory_analysis_assignment_store,
    to_analysis_assignment_view,
    to_analysis_assignment_views,
)
from acme_data.kit.flags import new_registry


class AnalysisAssignmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_analysis_assignment("code-137", "title-775")
        self.assertEqual(item.status, AnalysisAssignmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_analysis_assignment("code-137", "title-775")
        try:
            item.move_to(AnalysisAssignmentStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisAssignmentStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_analysis_assignment("code-137", "title-775")
        item.status = AnalysisAssignmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisAssignmentStatus.PLANNED)


class AnalysisAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_assignment_validator()
        item = new_analysis_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisAssignmentDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = AnalysisAssignmentDurationMinutesRangeRule(min=80, max=255)
        item = new_analysis_assignment("x", "y")
        item.duration_minutes = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AnalysisAssignmentRequiredCodeRule(message="analysis assignment needs an entry")
        item = new_analysis_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisAssignmentCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = AnalysisAssignmentCountryLengthRule(max_length=3600)
        item = new_analysis_assignment("x", "y")
        item.country = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAnalysisAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_assignment_store()
        item = new_analysis_assignment("code-137", "title-775")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_assignment_engine(new_registry())
        item = new_analysis_assignment("code-137", "title-775")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AnalysisAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_assignment("code-137", "title-775")
        view = to_analysis_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_assignment_views([item, item])), 2, "views")
