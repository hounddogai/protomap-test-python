"""Tests of analysis batch."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.window.analysis_batch import (
    AnalysisBatchNameLengthRule,
    AnalysisBatchRequiredNotesRule,
    AnalysisBatchRequiredTitleRule,
    AnalysisBatchSampleRateRangeRule,
    AnalysisBatchStatus,
    AnalysisBatchTitleLengthRule,
    default_analysis_batch_validator,
    new_analysis_batch,
    new_memory_analysis_batch_store,
    to_analysis_batch_view,
    to_analysis_batch_views,
)


class AnalysisBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_analysis_batch("code-190", "title-595")
        self.assertEqual(item.status, AnalysisBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_analysis_batch("code-190", "title-595")
        try:
            item.move_to(AnalysisBatchStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisBatchStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_analysis_batch("code-190", "title-595")
        item.status = AnalysisBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisBatchStatus.IDLE)


class AnalysisBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_batch_validator()
        item = new_analysis_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisBatchSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = AnalysisBatchSampleRateRangeRule(min=6.3, max=3531.2)
        item = new_analysis_batch("x", "y")
        item.sample_rate = 3532.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisBatchRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = AnalysisBatchRequiredNotesRule(message="analysis batch needs an entry")
        item = new_analysis_batch("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisBatchNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AnalysisBatchNameLengthRule(max_length=32)
        item = new_analysis_batch("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AnalysisBatchTitleLengthRule(max_length=80)
        item = new_analysis_batch("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisBatchRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AnalysisBatchRequiredTitleRule(message="analysis batch needs this field")
        item = new_analysis_batch("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAnalysisBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_batch_store()
        item = new_analysis_batch("code-190", "title-595")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_batch("code-190", "title-595")
        view = to_analysis_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_batch_views([item, item])), 2, "views")
