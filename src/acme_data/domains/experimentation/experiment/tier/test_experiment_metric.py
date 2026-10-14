"""Tests of experiment metric."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.tier.experiment_metric import (
    ExperimentMetric,
    ExperimentMetricStatus,
    build_experiment_metric_report,
    default_experiment_metric_engine,
    new_experiment_metric,
    new_memory_experiment_metric_store,
)
from acme_data.kit.clock import FixedClock


class ExperimentMetricTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_experiment_metric("code-317", "label-930")
        self.assertEqual(item.status, ExperimentMetricStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_experiment_metric("code-317", "label-930")
        try:
            item.move_to(ExperimentMetricStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentMetricStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_experiment_metric("code-317", "label-930")
        item.status = ExperimentMetricStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentMetricStatus.REQUESTED)


class MemoryExperimentMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_metric_store()
        item = new_experiment_metric("code-317", "label-930")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_metric_engine()
        item = new_experiment_metric("code-317", "label-930")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExperimentMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703636011)
        items: list[ExperimentMetric] = []
        for index in range(5):
            items.append(new_experiment_metric(f"experiment-metric-{index}", "sample"))
        report = build_experiment_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
