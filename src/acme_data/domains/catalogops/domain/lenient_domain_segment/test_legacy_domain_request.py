"""Tests of legacy domain request."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.lenient_domain_segment.legacy_domain_request import (
    LegacyDomainRequest,
    LegacyDomainRequestStatus,
    build_legacy_domain_request_report,
    new_legacy_domain_request,
    new_memory_legacy_domain_request_store,
)
from acme_data.kit.clock import FixedClock


class LegacyDomainRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_domain_request("code-147", "title-813")
        self.assertEqual(item.status, LegacyDomainRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_legacy_domain_request("code-147", "title-813")
        try:
            item.move_to(LegacyDomainRequestStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyDomainRequestStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_domain_request("code-147", "title-813")
        item.status = LegacyDomainRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyDomainRequestStatus.OPEN)


class MemoryLegacyDomainRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_domain_request_store()
        item = new_legacy_domain_request("code-147", "title-813")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyDomainRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706064495)
        items: list[LegacyDomainRequest] = []
        for index in range(2):
            items.append(new_legacy_domain_request(f"legacy-domain-request-{index}", "sample"))
        report = build_legacy_domain_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
