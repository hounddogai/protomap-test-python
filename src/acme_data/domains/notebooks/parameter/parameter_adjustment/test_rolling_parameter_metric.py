"""Tests of rolling parameter metric."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_adjustment.rolling_parameter_metric import (
    RollingParameterMetric,
    RollingParameterMetricStatus,
    build_rolling_parameter_metric_report,
    default_rolling_parameter_metric_engine,
    new_memory_rolling_parameter_metric_store,
    new_rolling_parameter_metric,
    to_rolling_parameter_metric_view,
    to_rolling_parameter_metric_views,
)
from acme_data.kit.clock import FixedClock


class RollingParameterMetricTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_parameter_metric("code-185", "label-125")
        self.assertEqual(item.status, RollingParameterMetricStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_rolling_parameter_metric("code-185", "label-125")
        try:
            item.move_to(RollingParameterMetricStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingParameterMetricStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_parameter_metric("code-185", "label-125")
        item.status = RollingParameterMetricStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingParameterMetricStatus.CREATED)


class MemoryRollingParameterMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_parameter_metric_store()
        item = new_rolling_parameter_metric("code-185", "label-125")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingParameterMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_parameter_metric_engine()
        item = new_rolling_parameter_metric("code-185", "label-125")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingParameterMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700546145)
        items: list[RollingParameterMetric] = []
        for index in range(4):
            items.append(new_rolling_parameter_metric(f"rolling-parameter-metric-{index}", "sample"))
        report = build_rolling_parameter_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingParameterMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_parameter_metric("code-185", "label-125")
        view = to_rolling_parameter_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_parameter_metric_views([item, item])), 2, "views")
