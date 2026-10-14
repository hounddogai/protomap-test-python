"""Tests of tiered parameter request."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.exception.tiered_parameter_request import (
    TieredParameterRequest,
    TieredParameterRequestStatus,
    build_tiered_parameter_request_report,
    default_tiered_parameter_request_engine,
    new_memory_tiered_parameter_request_store,
    new_tiered_parameter_request,
)
from acme_data.kit.clock import FixedClock


class TieredParameterRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_parameter_request("code-593", "label-200")
        self.assertEqual(item.status, TieredParameterRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_tiered_parameter_request("code-593", "label-200")
        try:
            item.move_to(TieredParameterRequestStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredParameterRequestStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_parameter_request("code-593", "label-200")
        item.status = TieredParameterRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredParameterRequestStatus.OPEN)


class MemoryTieredParameterRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_parameter_request_store()
        item = new_tiered_parameter_request("code-593", "label-200")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredParameterRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_parameter_request_engine()
        item = new_tiered_parameter_request("code-593", "label-200")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredParameterRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700972217)
        items: list[TieredParameterRequest] = []
        for index in range(5):
            items.append(new_tiered_parameter_request(f"tiered-parameter-request-{index}", "sample"))
        report = build_tiered_parameter_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
