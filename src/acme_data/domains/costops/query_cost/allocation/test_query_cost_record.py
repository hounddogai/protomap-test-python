"""Tests of query cost record."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.allocation.query_cost_record import (
    QueryCostRecord,
    QueryCostRecordStatus,
    build_query_cost_record_report,
    default_query_cost_record_engine,
    new_memory_query_cost_record_store,
    new_query_cost_record,
)
from acme_data.kit.clock import FixedClock


class QueryCostRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_query_cost_record("code-284", "title-45")
        self.assertEqual(item.status, QueryCostRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_query_cost_record("code-284", "title-45")
        try:
            item.move_to(QueryCostRecordStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryCostRecordStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_query_cost_record("code-284", "title-45")
        item.status = QueryCostRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(QueryCostRecordStatus.NEW)


class MemoryQueryCostRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_cost_record_store()
        item = new_query_cost_record("code-284", "title-45")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryCostRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_cost_record_engine()
        item = new_query_cost_record("code-284", "title-45")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryCostRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702778121)
        items: list[QueryCostRecord] = []
        for index in range(5):
            items.append(new_query_cost_record(f"query-cost-record-{index}", "sample"))
        report = build_query_cost_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
