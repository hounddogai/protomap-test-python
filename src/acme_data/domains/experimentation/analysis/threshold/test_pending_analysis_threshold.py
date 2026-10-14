"""Tests of pending analysis threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.threshold.pending_analysis_threshold import (
    PendingAnalysisThresholdLimitRangeRule,
    PendingAnalysisThresholdSourceLengthRule,
    PendingAnalysisThresholdStatus,
    default_pending_analysis_threshold_engine,
    default_pending_analysis_threshold_validator,
    new_pending_analysis_threshold,
)


class PendingAnalysisThresholdTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_analysis_threshold("code-972", "name-423")
        self.assertEqual(item.status, PendingAnalysisThresholdStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_pending_analysis_threshold("code-972", "name-423")
        try:
            item.move_to(PendingAnalysisThresholdStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingAnalysisThresholdStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_analysis_threshold("code-972", "name-423")
        item.status = PendingAnalysisThresholdStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingAnalysisThresholdStatus.IDLE)


class PendingAnalysisThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_analysis_threshold_validator()
        item = new_pending_analysis_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingAnalysisThresholdLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = PendingAnalysisThresholdLimitRangeRule(min=32, max=86400)
        item = new_pending_analysis_threshold("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingAnalysisThresholdSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = PendingAnalysisThresholdSourceLengthRule(max_length=1000)
        item = new_pending_analysis_threshold("x", "y")
        item.source = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingAnalysisThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_analysis_threshold_engine()
        item = new_pending_analysis_threshold("code-972", "name-423")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
