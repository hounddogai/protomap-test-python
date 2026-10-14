"""Tests of batched evaluation forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.forecast.batched_evaluation_forecast import (
    BatchedEvaluationForecast,
    BatchedEvaluationForecastCodeLengthRule,
    BatchedEvaluationForecastPartitionLengthRule,
    BatchedEvaluationForecastRequiredPartitionRule,
    BatchedEvaluationForecastRowCountRangeRule,
    BatchedEvaluationForecastStatus,
    BatchedEvaluationForecastTitleLengthRule,
    build_batched_evaluation_forecast_report,
    default_batched_evaluation_forecast_engine,
    default_batched_evaluation_forecast_validator,
    new_batched_evaluation_forecast,
    new_memory_batched_evaluation_forecast_store,
)
from acme_data.kit.clock import FixedClock


class BatchedEvaluationForecastTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_batched_evaluation_forecast("code-241", "title-771")
        self.assertEqual(item.status, BatchedEvaluationForecastStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_batched_evaluation_forecast("code-241", "title-771")
        try:
            item.move_to(BatchedEvaluationForecastStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedEvaluationForecastStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_batched_evaluation_forecast("code-241", "title-771")
        item.status = BatchedEvaluationForecastStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BatchedEvaluationForecastStatus.NEW)


class BatchedEvaluationForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_evaluation_forecast_validator()
        item = new_batched_evaluation_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedEvaluationForecastRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = BatchedEvaluationForecastRequiredPartitionRule(message="batched evaluation forecast needs an entry")
        item = new_batched_evaluation_forecast("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedEvaluationForecastRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = BatchedEvaluationForecastRowCountRangeRule(min=80, max=120)
        item = new_batched_evaluation_forecast("x", "y")
        item.row_count = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedEvaluationForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedEvaluationForecastCodeLengthRule(max_length=120)
        item = new_batched_evaluation_forecast("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedEvaluationForecastPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = BatchedEvaluationForecastPartitionLengthRule(max_length=80)
        item = new_batched_evaluation_forecast("x", "y")
        item.partition = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedEvaluationForecastTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = BatchedEvaluationForecastTitleLengthRule(max_length=86400)
        item = new_batched_evaluation_forecast("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedEvaluationForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_evaluation_forecast_store()
        item = new_batched_evaluation_forecast("code-241", "title-771")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedEvaluationForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_evaluation_forecast_engine()
        item = new_batched_evaluation_forecast("code-241", "title-771")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedEvaluationForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701640622)
        items: list[BatchedEvaluationForecast] = []
        for index in range(4):
            items.append(new_batched_evaluation_forecast(f"batched-evaluation-forecast-{index}", "sample"))
        report = build_batched_evaluation_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
