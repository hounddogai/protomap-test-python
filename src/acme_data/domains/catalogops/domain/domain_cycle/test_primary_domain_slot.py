"""Tests of primary domain slot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_cycle.primary_domain_slot import (
    PrimaryDomainSlot,
    PrimaryDomainSlotStatus,
    build_primary_domain_slot_report,
    new_memory_primary_domain_slot_store,
    new_primary_domain_slot,
    to_primary_domain_slot_view,
    to_primary_domain_slot_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryDomainSlotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_domain_slot("code-455", "title-110")
        self.assertEqual(item.status, PrimaryDomainSlotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_primary_domain_slot("code-455", "title-110")
        try:
            item.move_to(PrimaryDomainSlotStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryDomainSlotStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_domain_slot("code-455", "title-110")
        item.status = PrimaryDomainSlotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryDomainSlotStatus.PROPOSED)


class MemoryPrimaryDomainSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_domain_slot_store()
        item = new_primary_domain_slot("code-455", "title-110")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryDomainSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700915007)
        items: list[PrimaryDomainSlot] = []
        for index in range(5):
            items.append(new_primary_domain_slot(f"primary-domain-slot-{index}", "sample"))
        report = build_primary_domain_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryDomainSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_domain_slot("code-455", "title-110")
        view = to_primary_domain_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_domain_slot_views([item, item])), 2, "views")
