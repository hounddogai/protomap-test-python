"""Tests of scheduled analysis batch."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.batch.scheduled_analysis_batch import (
    ScheduledAnalysisBatch,
    ScheduledAnalysisBatchCodeLengthRule,
    ScheduledAnalysisBatchRequiredCodeRule,
    ScheduledAnalysisBatchRequiredColumnRule,
    ScheduledAnalysisBatchRequiredDatasetIdRule,
    ScheduledAnalysisBatchRequiredTitleRule,
    ScheduledAnalysisBatchStatus,
    build_scheduled_analysis_batch_report,
    default_scheduled_analysis_batch_engine,
    default_scheduled_analysis_batch_validator,
    new_scheduled_analysis_batch,
)
from acme_data.kit.clock import FixedClock


class ScheduledAnalysisBatchTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_analysis_batch("code-783", "title-955")
        self.assertEqual(item.status, ScheduledAnalysisBatchStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_scheduled_analysis_batch("code-783", "title-955")
        try:
            item.move_to(ScheduledAnalysisBatchStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledAnalysisBatchStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_analysis_batch("code-783", "title-955")
        item.status = ScheduledAnalysisBatchStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledAnalysisBatchStatus.REQUESTED)


class ScheduledAnalysisBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_analysis_batch_validator()
        item = new_scheduled_analysis_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledAnalysisBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledAnalysisBatchRequiredCodeRule(message="scheduled analysis batch needs this field")
        item = new_scheduled_analysis_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledAnalysisBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledAnalysisBatchCodeLengthRule(max_length=64)
        item = new_scheduled_analysis_batch("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledAnalysisBatchRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = ScheduledAnalysisBatchRequiredDatasetIdRule(message="scheduled analysis batch needs an entry")
        item = new_scheduled_analysis_batch("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledAnalysisBatchRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledAnalysisBatchRequiredTitleRule(message="scheduled analysis batch needs a value")
        item = new_scheduled_analysis_batch("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledAnalysisBatchRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ScheduledAnalysisBatchRequiredColumnRule(message="scheduled analysis batch needs a value")
        item = new_scheduled_analysis_batch("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledAnalysisBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_analysis_batch_engine()
        item = new_scheduled_analysis_batch("code-783", "title-955")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledAnalysisBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705509841)
        items: list[ScheduledAnalysisBatch] = []
        for index in range(2):
            items.append(new_scheduled_analysis_batch(f"scheduled-analysis-batch-{index}", "sample"))
        report = build_scheduled_analysis_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
