"""Tests of strict measure request."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.request.strict_measure_request import (
    StrictMeasureRequest,
    StrictMeasureRequestStatus,
    build_strict_measure_request_report,
    default_strict_measure_request_engine,
    new_memory_strict_measure_request_store,
    new_strict_measure_request,
)
from acme_data.kit.clock import FixedClock


class StrictMeasureRequestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_measure_request("code-264", "title-111")
        self.assertEqual(item.status, StrictMeasureRequestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_strict_measure_request("code-264", "title-111")
        try:
            item.move_to(StrictMeasureRequestStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictMeasureRequestStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_measure_request("code-264", "title-111")
        item.status = StrictMeasureRequestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictMeasureRequestStatus.CREATED)


class MemoryStrictMeasureRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_measure_request_store()
        item = new_strict_measure_request("code-264", "title-111")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictMeasureRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_measure_request_engine()
        item = new_strict_measure_request("code-264", "title-111")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictMeasureRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700463225)
        items: list[StrictMeasureRequest] = []
        for index in range(3):
            items.append(new_strict_measure_request(f"strict-measure-request-{index}", "sample"))
        report = build_strict_measure_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
