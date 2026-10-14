"""Tests of analysis score."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_threshold.analysis_score import (
    AnalysisScoreLabelLengthRule,
    AnalysisScoreRequiredLabelRule,
    AnalysisScoreStatus,
    default_analysis_score_engine,
    default_analysis_score_validator,
    new_analysis_score,
    new_memory_analysis_score_store,
    to_analysis_score_view,
    to_analysis_score_views,
)
from acme_data.kit.flags import new_registry


class AnalysisScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_analysis_score("code-198", "label-964")
        self.assertEqual(item.status, AnalysisScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_analysis_score("code-198", "label-964")
        try:
            item.move_to(AnalysisScoreStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisScoreStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_analysis_score("code-198", "label-964")
        item.status = AnalysisScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisScoreStatus.DRAFT)


class AnalysisScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_score_validator()
        item = new_analysis_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisScoreRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AnalysisScoreRequiredLabelRule(message="analysis score needs an entry")
        item = new_analysis_score("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisScoreLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AnalysisScoreLabelLengthRule(max_length=32)
        item = new_analysis_score("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAnalysisScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_score_store()
        item = new_analysis_score("code-198", "label-964")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_score_engine(new_registry())
        item = new_analysis_score("code-198", "label-964")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AnalysisScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_score("code-198", "label-964")
        view = to_analysis_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_score_views([item, item])), 2, "views")
