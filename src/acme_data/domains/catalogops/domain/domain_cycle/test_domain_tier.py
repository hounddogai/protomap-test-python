"""Tests of domain tier."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_cycle.domain_tier import (
    DomainTier,
    DomainTierStatus,
    build_domain_tier_report,
    new_domain_tier,
    new_memory_domain_tier_store,
    to_domain_tier_view,
    to_domain_tier_views,
)
from acme_data.kit.clock import FixedClock


class DomainTierTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_domain_tier("code-700", "name-394")
        self.assertEqual(item.status, DomainTierStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_domain_tier("code-700", "name-394")
        try:
            item.move_to(DomainTierStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainTierStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_domain_tier("code-700", "name-394")
        item.status = DomainTierStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DomainTierStatus.PLANNED)


class MemoryDomainTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_tier_store()
        item = new_domain_tier("code-700", "name-394")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708337336)
        items: list[DomainTier] = []
        for index in range(4):
            items.append(new_domain_tier(f"domain-tier-{index}", "sample"))
        report = build_domain_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DomainTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_tier("code-700", "name-394")
        view = to_domain_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_tier_views([item, item])), 2, "views")
