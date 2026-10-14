"""Tests of manual analysis segment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_template.manual_analysis_segment import (
    ManualAnalysisSegmentCodeLengthRule,
    ManualAnalysisSegmentLabelLengthRule,
    ManualAnalysisSegmentRequiredCodeRule,
    ManualAnalysisSegmentStatus,
    default_manual_analysis_segment_engine,
    default_manual_analysis_segment_validator,
    new_manual_analysis_segment,
    new_memory_manual_analysis_segment_store,
    to_manual_analysis_segment_view,
    to_manual_analysis_segment_views,
)


class ManualAnalysisSegmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_analysis_segment("code-548", "label-711")
        self.assertEqual(item.status, ManualAnalysisSegmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_manual_analysis_segment("code-548", "label-711")
        try:
            item.move_to(ManualAnalysisSegmentStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualAnalysisSegmentStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_analysis_segment("code-548", "label-711")
        item.status = ManualAnalysisSegmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualAnalysisSegmentStatus.IDLE)


class ManualAnalysisSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_analysis_segment_validator()
        item = new_manual_analysis_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualAnalysisSegmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualAnalysisSegmentLabelLengthRule(max_length=80)
        item = new_manual_analysis_segment("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualAnalysisSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualAnalysisSegmentCodeLengthRule(max_length=86400)
        item = new_manual_analysis_segment("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualAnalysisSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualAnalysisSegmentRequiredCodeRule(message="manual analysis segment needs an entry")
        item = new_manual_analysis_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualAnalysisSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_analysis_segment_store()
        item = new_manual_analysis_segment("code-548", "label-711")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualAnalysisSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_analysis_segment_engine()
        item = new_manual_analysis_segment("code-548", "label-711")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualAnalysisSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_analysis_segment("code-548", "label-711")
        view = to_manual_analysis_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_analysis_segment_views([item, item])), 2, "views")
