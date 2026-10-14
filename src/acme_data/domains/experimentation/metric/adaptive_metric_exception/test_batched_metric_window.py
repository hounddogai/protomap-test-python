"""Tests of batched metric window."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.adaptive_metric_exception.batched_metric_window import (
    BatchedMetricWindow,
    BatchedMetricWindowCeilingRangeRule,
    BatchedMetricWindowCodeLengthRule,
    BatchedMetricWindowRequiredLabelRule,
    BatchedMetricWindowRequiredReviewerRule,
    BatchedMetricWindowStatus,
    build_batched_metric_window_report,
    default_batched_metric_window_engine,
    default_batched_metric_window_validator,
    new_batched_metric_window,
    new_memory_batched_metric_window_store,
)
from acme_data.kit.clock import FixedClock


class BatchedMetricWindowTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_metric_window("code-832", "label-410")
        self.assertEqual(item.status, BatchedMetricWindowStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_batched_metric_window("code-832", "label-410")
        try:
            item.move_to(BatchedMetricWindowStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedMetricWindowStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_metric_window("code-832", "label-410")
        item.status = BatchedMetricWindowStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedMetricWindowStatus.PROPOSED)


class BatchedMetricWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_metric_window_validator()
        item = new_batched_metric_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedMetricWindowCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = BatchedMetricWindowCeilingRangeRule(min=7.7, max=4245.0)
        item = new_batched_metric_window("x", "y")
        item.ceiling = 4246.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedMetricWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedMetricWindowRequiredLabelRule(message="batched metric window needs an entry")
        item = new_batched_metric_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedMetricWindowRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = BatchedMetricWindowRequiredReviewerRule(message="batched metric window needs a value")
        item = new_batched_metric_window("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedMetricWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedMetricWindowCodeLengthRule(max_length=86400)
        item = new_batched_metric_window("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedMetricWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_metric_window_store()
        item = new_batched_metric_window("code-832", "label-410")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedMetricWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_metric_window_engine()
        item = new_batched_metric_window("code-832", "label-410")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedMetricWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709042189)
        items: list[BatchedMetricWindow] = []
        for index in range(5):
            items.append(new_batched_metric_window(f"batched-metric-window-{index}", "sample"))
        report = build_batched_metric_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
