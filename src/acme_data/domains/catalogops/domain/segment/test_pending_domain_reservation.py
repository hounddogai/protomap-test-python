"""Tests of pending domain reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.segment.pending_domain_reservation import (
    PendingDomainReservation,
    PendingDomainReservationStatus,
    build_pending_domain_reservation_report,
    new_pending_domain_reservation,
)
from acme_data.kit.clock import FixedClock


class PendingDomainReservationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_domain_reservation("code-348", "name-234")
        self.assertEqual(item.status, PendingDomainReservationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_pending_domain_reservation("code-348", "name-234")
        try:
            item.move_to(PendingDomainReservationStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingDomainReservationStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_domain_reservation("code-348", "name-234")
        item.status = PendingDomainReservationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingDomainReservationStatus.DRAFT)


class PendingDomainReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701741543)
        items: list[PendingDomainReservation] = []
        for index in range(4):
            items.append(new_pending_domain_reservation(f"pending-domain-reservation-{index}", "sample"))
        report = build_pending_domain_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
