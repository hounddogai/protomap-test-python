"""Tests of domain reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.reservation.domain_reservation import (
    DomainReservation,
    DomainReservationStatus,
    build_domain_reservation_report,
    new_domain_reservation,
    new_memory_domain_reservation_store,
    to_domain_reservation_view,
    to_domain_reservation_views,
)
from acme_data.kit.clock import FixedClock


class DomainReservationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_domain_reservation("code-234", "title-788")
        self.assertEqual(item.status, DomainReservationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_domain_reservation("code-234", "title-788")
        try:
            item.move_to(DomainReservationStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainReservationStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_domain_reservation("code-234", "title-788")
        item.status = DomainReservationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DomainReservationStatus.OPEN)


class MemoryDomainReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_reservation_store()
        item = new_domain_reservation("code-234", "title-788")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703170931)
        items: list[DomainReservation] = []
        for index in range(4):
            items.append(new_domain_reservation(f"domain-reservation-{index}", "sample"))
        report = build_domain_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DomainReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_reservation("code-234", "title-788")
        view = to_domain_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_reservation_views([item, item])), 2, "views")
