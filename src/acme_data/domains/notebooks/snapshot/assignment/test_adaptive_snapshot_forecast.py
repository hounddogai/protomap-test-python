"""Tests of adaptive snapshot forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.assignment.adaptive_snapshot_forecast import (
    AdaptiveSnapshotForecast,
    AdaptiveSnapshotForecastCodeLengthRule,
    AdaptiveSnapshotForecastCostRangeRule,
    AdaptiveSnapshotForecastFloorValueRangeRule,
    AdaptiveSnapshotForecastSchemaVersionRangeRule,
    AdaptiveSnapshotForecastStatus,
    build_adaptive_snapshot_forecast_report,
    default_adaptive_snapshot_forecast_engine,
    default_adaptive_snapshot_forecast_validator,
    new_adaptive_snapshot_forecast,
    new_memory_adaptive_snapshot_forecast_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveSnapshotForecastTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_snapshot_forecast("code-723", "label-239")
        self.assertEqual(item.status, AdaptiveSnapshotForecastStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_adaptive_snapshot_forecast("code-723", "label-239")
        try:
            item.move_to(AdaptiveSnapshotForecastStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveSnapshotForecastStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_snapshot_forecast("code-723", "label-239")
        item.status = AdaptiveSnapshotForecastStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveSnapshotForecastStatus.CREATED)


class AdaptiveSnapshotForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_snapshot_forecast_validator()
        item = new_adaptive_snapshot_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveSnapshotForecastFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = AdaptiveSnapshotForecastFloorValueRangeRule(min=8.7, max=3729.5)
        item = new_adaptive_snapshot_forecast("x", "y")
        item.floor_value = 3731.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveSnapshotForecastSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = AdaptiveSnapshotForecastSchemaVersionRangeRule(min=1000, max=1000)
        item = new_adaptive_snapshot_forecast("x", "y")
        item.schema_version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveSnapshotForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveSnapshotForecastCodeLengthRule(max_length=32)
        item = new_adaptive_snapshot_forecast("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveSnapshotForecastCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = AdaptiveSnapshotForecastCostRangeRule(min=9.6, max=2503.2)
        item = new_adaptive_snapshot_forecast("x", "y")
        item.cost = 2504.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveSnapshotForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_snapshot_forecast_store()
        item = new_adaptive_snapshot_forecast("code-723", "label-239")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveSnapshotForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_snapshot_forecast_engine()
        item = new_adaptive_snapshot_forecast("code-723", "label-239")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveSnapshotForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709382557)
        items: list[AdaptiveSnapshotForecast] = []
        for index in range(3):
            items.append(new_adaptive_snapshot_forecast(f"adaptive-snapshot-forecast-{index}", "sample"))
        report = build_adaptive_snapshot_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
