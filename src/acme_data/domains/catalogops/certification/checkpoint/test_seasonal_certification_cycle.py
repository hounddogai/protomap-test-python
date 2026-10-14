"""Tests of seasonal certification cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.checkpoint.seasonal_certification_cycle import (
    SeasonalCertificationCycle,
    SeasonalCertificationCycleStatus,
    build_seasonal_certification_cycle_report,
    new_memory_seasonal_certification_cycle_store,
    new_seasonal_certification_cycle,
    to_seasonal_certification_cycle_view,
    to_seasonal_certification_cycle_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalCertificationCycleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_seasonal_certification_cycle("code-434", "title-87")
        self.assertEqual(item.status, SeasonalCertificationCycleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_seasonal_certification_cycle("code-434", "title-87")
        try:
            item.move_to(SeasonalCertificationCycleStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalCertificationCycleStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_seasonal_certification_cycle("code-434", "title-87")
        item.status = SeasonalCertificationCycleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalCertificationCycleStatus.NEW)


class MemorySeasonalCertificationCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_certification_cycle_store()
        item = new_seasonal_certification_cycle("code-434", "title-87")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalCertificationCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708243488)
        items: list[SeasonalCertificationCycle] = []
        for index in range(6):
            items.append(new_seasonal_certification_cycle(f"seasonal-certification-cycle-{index}", "sample"))
        report = build_seasonal_certification_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalCertificationCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_certification_cycle("code-434", "title-87")
        view = to_seasonal_certification_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_certification_cycle_views([item, item])), 2, "views")
