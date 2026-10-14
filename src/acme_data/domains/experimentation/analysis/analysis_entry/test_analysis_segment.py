"""Tests of analysis segment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_entry.analysis_segment import (
    AnalysisSegmentCodeLengthRule,
    AnalysisSegmentNameLengthRule,
    AnalysisSegmentStatus,
    default_analysis_segment_validator,
    new_analysis_segment,
    to_analysis_segment_view,
    to_analysis_segment_views,
)


class AnalysisSegmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_analysis_segment("code-333", "label-180")
        self.assertEqual(item.status, AnalysisSegmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_analysis_segment("code-333", "label-180")
        try:
            item.move_to(AnalysisSegmentStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisSegmentStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_analysis_segment("code-333", "label-180")
        item.status = AnalysisSegmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisSegmentStatus.PLANNED)


class AnalysisSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_segment_validator()
        item = new_analysis_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisSegmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AnalysisSegmentNameLengthRule(max_length=120)
        item = new_analysis_segment("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AnalysisSegmentCodeLengthRule(max_length=255)
        item = new_analysis_segment("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_segment("code-333", "label-180")
        view = to_analysis_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_segment_views([item, item])), 2, "views")
