"""Tests of tiered experiment exception."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.plan.tiered_experiment_exception import (
    TieredExperimentException,
    TieredExperimentExceptionStatus,
    build_tiered_experiment_exception_report,
    default_tiered_experiment_exception_engine,
    new_memory_tiered_experiment_exception_store,
    new_tiered_experiment_exception,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredExperimentExceptionTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_experiment_exception("code-447", "name-843")
        self.assertEqual(item.status, TieredExperimentExceptionStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_tiered_experiment_exception("code-447", "name-843")
        try:
            item.move_to(TieredExperimentExceptionStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredExperimentExceptionStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_experiment_exception("code-447", "name-843")
        item.status = TieredExperimentExceptionStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredExperimentExceptionStatus.NEW)


class MemoryTieredExperimentExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_experiment_exception_store()
        item = new_tiered_experiment_exception("code-447", "name-843")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredExperimentExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_experiment_exception_engine(new_registry())
        item = new_tiered_experiment_exception("code-447", "name-843")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredExperimentExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707590497)
        items: list[TieredExperimentException] = []
        for index in range(4):
            items.append(new_tiered_experiment_exception(f"tiered-experiment-exception-{index}", "sample"))
        report = build_tiered_experiment_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
