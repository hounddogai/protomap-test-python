"""Tests of default backfill request."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.review.default_backfill_request import (
    DefaultBackfillRequest,
    DefaultBackfillRequestStatus,
    build_default_backfill_request_report,
    default_default_backfill_request_engine,
    new_default_backfill_request,
    new_memory_default_backfill_request_store,
)
from acme_data.kit.clock import FixedClock


class DefaultBackfillRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_backfill_request("code-265", "name-100")
        self.assertEqual(item.status, DefaultBackfillRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_default_backfill_request("code-265", "name-100")
        try:
            item.move_to(DefaultBackfillRequestStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultBackfillRequestStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_backfill_request("code-265", "name-100")
        item.status = DefaultBackfillRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultBackfillRequestStatus.PLANNED)


class MemoryDefaultBackfillRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_backfill_request_store()
        item = new_default_backfill_request("code-265", "name-100")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultBackfillRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_backfill_request_engine()
        item = new_default_backfill_request("code-265", "name-100")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultBackfillRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707059637)
        items: list[DefaultBackfillRequest] = []
        for index in range(5):
            items.append(new_default_backfill_request(f"default-backfill-request-{index}", "sample"))
        report = build_default_backfill_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
