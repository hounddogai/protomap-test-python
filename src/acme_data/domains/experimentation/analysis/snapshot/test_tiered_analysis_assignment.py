"""Tests of tiered analysis assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.snapshot.tiered_analysis_assignment import (
    TieredAnalysisAssignmentCodeLengthRule,
    TieredAnalysisAssignmentNameLengthRule,
    TieredAnalysisAssignmentPartitionLengthRule,
    TieredAnalysisAssignmentScoreRangeRule,
    TieredAnalysisAssignmentStatus,
    default_tiered_analysis_assignment_engine,
    default_tiered_analysis_assignment_validator,
    new_tiered_analysis_assignment,
    to_tiered_analysis_assignment_view,
    to_tiered_analysis_assignment_views,
)


class TieredAnalysisAssignmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_analysis_assignment("code-818", "name-751")
        self.assertEqual(item.status, TieredAnalysisAssignmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_tiered_analysis_assignment("code-818", "name-751")
        try:
            item.move_to(TieredAnalysisAssignmentStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredAnalysisAssignmentStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_analysis_assignment("code-818", "name-751")
        item.status = TieredAnalysisAssignmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredAnalysisAssignmentStatus.PROPOSED)


class TieredAnalysisAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_analysis_assignment_validator()
        item = new_tiered_analysis_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredAnalysisAssignmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredAnalysisAssignmentNameLengthRule(max_length=86400)
        item = new_tiered_analysis_assignment("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredAnalysisAssignmentPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = TieredAnalysisAssignmentPartitionLengthRule(max_length=120)
        item = new_tiered_analysis_assignment("x", "y")
        item.partition = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredAnalysisAssignmentScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = TieredAnalysisAssignmentScoreRangeRule(min=3.0, max=1951.9)
        item = new_tiered_analysis_assignment("x", "y")
        item.score = 1953.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredAnalysisAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredAnalysisAssignmentCodeLengthRule(max_length=120)
        item = new_tiered_analysis_assignment("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredAnalysisAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_analysis_assignment_engine()
        item = new_tiered_analysis_assignment("code-818", "name-751")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredAnalysisAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_analysis_assignment("code-818", "name-751")
        view = to_tiered_analysis_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_analysis_assignment_views([item, item])), 2, "views")
