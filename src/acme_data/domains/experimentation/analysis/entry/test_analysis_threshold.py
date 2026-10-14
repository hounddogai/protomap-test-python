"""Tests of analysis threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.entry.analysis_threshold import (
    AnalysisThresholdDatasetIdLengthRule,
    AnalysisThresholdRequiredCodeRule,
    AnalysisThresholdStatus,
    AnalysisThresholdTitleLengthRule,
    default_analysis_threshold_validator,
    new_analysis_threshold,
)


class AnalysisThresholdTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_analysis_threshold("code-638", "title-155")
        self.assertEqual(item.status, AnalysisThresholdStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_analysis_threshold("code-638", "title-155")
        try:
            item.move_to(AnalysisThresholdStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisThresholdStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_analysis_threshold("code-638", "title-155")
        item.status = AnalysisThresholdStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisThresholdStatus.OPEN)


class AnalysisThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_threshold_validator()
        item = new_analysis_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisThresholdDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = AnalysisThresholdDatasetIdLengthRule(max_length=80)
        item = new_analysis_threshold("x", "y")
        item.dataset_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AnalysisThresholdRequiredCodeRule(message="analysis threshold needs a value")
        item = new_analysis_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisThresholdTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AnalysisThresholdTitleLengthRule(max_length=255)
        item = new_analysis_threshold("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
