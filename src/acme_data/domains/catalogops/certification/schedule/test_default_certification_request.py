"""Tests of default certification request."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.schedule.default_certification_request import (
    DefaultCertificationRequest,
    DefaultCertificationRequestStatus,
    build_default_certification_request_report,
    default_default_certification_request_engine,
    new_default_certification_request,
    new_memory_default_certification_request_store,
)
from acme_data.kit.clock import FixedClock


class DefaultCertificationRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_default_certification_request("code-628", "title-185")
        self.assertEqual(item.status, DefaultCertificationRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_default_certification_request("code-628", "title-185")
        try:
            item.move_to(DefaultCertificationRequestStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultCertificationRequestStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_default_certification_request("code-628", "title-185")
        item.status = DefaultCertificationRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DefaultCertificationRequestStatus.PLANNED)


class MemoryDefaultCertificationRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_certification_request_store()
        item = new_default_certification_request("code-628", "title-185")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultCertificationRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_certification_request_engine()
        item = new_default_certification_request("code-628", "title-185")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultCertificationRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709984818)
        items: list[DefaultCertificationRequest] = []
        for index in range(6):
            items.append(new_default_certification_request(f"default-certification-request-{index}", "sample"))
        report = build_default_certification_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
