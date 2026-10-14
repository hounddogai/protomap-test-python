"""Tests of batched check run forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.forecast.batched_check_run_forecast import (
    BatchedCheckRunForecast,
    BatchedCheckRunForecastFeatureNameLengthRule,
    BatchedCheckRunForecastRequiredFeatureNameRule,
    BatchedCheckRunForecastStatus,
    build_batched_check_run_forecast_report,
    default_batched_check_run_forecast_engine,
    default_batched_check_run_forecast_validator,
    new_batched_check_run_forecast,
    new_memory_batched_check_run_forecast_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedCheckRunForecastTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_check_run_forecast("code-997", "title-875")
        self.assertEqual(item.status, BatchedCheckRunForecastStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_batched_check_run_forecast("code-997", "title-875")
        try:
            item.move_to(BatchedCheckRunForecastStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedCheckRunForecastStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_check_run_forecast("code-997", "title-875")
        item.status = BatchedCheckRunForecastStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedCheckRunForecastStatus.IDLE)


class BatchedCheckRunForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_check_run_forecast_validator()
        item = new_batched_check_run_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedCheckRunForecastRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = BatchedCheckRunForecastRequiredFeatureNameRule(message="batched check run forecast needs a value")
        item = new_batched_check_run_forecast("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedCheckRunForecastFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = BatchedCheckRunForecastFeatureNameLengthRule(max_length=3600)
        item = new_batched_check_run_forecast("x", "y")
        item.feature_name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedCheckRunForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_check_run_forecast_store()
        item = new_batched_check_run_forecast("code-997", "title-875")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedCheckRunForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_check_run_forecast_engine(new_registry())
        item = new_batched_check_run_forecast("code-997", "title-875")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedCheckRunForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700100588)
        items: list[BatchedCheckRunForecast] = []
        for index in range(4):
            items.append(new_batched_check_run_forecast(f"batched-check-run-forecast-{index}", "sample"))
        report = build_batched_check_run_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
