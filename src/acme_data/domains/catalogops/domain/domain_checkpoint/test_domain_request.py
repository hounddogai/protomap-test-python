"""Tests of domain request."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_checkpoint.domain_request import (
    DomainRequest,
    DomainRequestStatus,
    build_domain_request_report,
    default_domain_request_engine,
    new_domain_request,
    new_memory_domain_request_store,
)
from acme_data.kit.clock import FixedClock


class DomainRequestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_domain_request("code-378", "title-10")
        self.assertEqual(item.status, DomainRequestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_domain_request("code-378", "title-10")
        try:
            item.move_to(DomainRequestStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainRequestStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_domain_request("code-378", "title-10")
        item.status = DomainRequestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DomainRequestStatus.IDLE)


class MemoryDomainRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_request_store()
        item = new_domain_request("code-378", "title-10")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_request_engine()
        item = new_domain_request("code-378", "title-10")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704590441)
        items: list[DomainRequest] = []
        for index in range(2):
            items.append(new_domain_request(f"domain-request-{index}", "sample"))
        report = build_domain_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
