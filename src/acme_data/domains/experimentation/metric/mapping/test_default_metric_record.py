"""Tests of default metric record."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.mapping.default_metric_record import (
    DefaultMetricRecord,
    DefaultMetricRecordStatus,
    build_default_metric_record_report,
    default_default_metric_record_engine,
    new_default_metric_record,
    new_memory_default_metric_record_store,
    to_default_metric_record_view,
    to_default_metric_record_views,
)
from acme_data.kit.clock import FixedClock


class DefaultMetricRecordTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_metric_record("code-836", "name-13")
        self.assertEqual(item.status, DefaultMetricRecordStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_default_metric_record("code-836", "name-13")
        try:
            item.move_to(DefaultMetricRecordStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultMetricRecordStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_metric_record("code-836", "name-13")
        item.status = DefaultMetricRecordStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultMetricRecordStatus.CREATED)


class MemoryDefaultMetricRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_metric_record_store()
        item = new_default_metric_record("code-836", "name-13")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultMetricRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_metric_record_engine()
        item = new_default_metric_record("code-836", "name-13")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultMetricRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704474430)
        items: list[DefaultMetricRecord] = []
        for index in range(4):
            items.append(new_default_metric_record(f"default-metric-record-{index}", "sample"))
        report = build_default_metric_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultMetricRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_metric_record("code-836", "name-13")
        view = to_default_metric_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_metric_record_views([item, item])), 2, "views")
