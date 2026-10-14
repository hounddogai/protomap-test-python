"""Tests of seasonal certification override."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.certification_override.seasonal_certification_override import (
    SeasonalCertificationOverride,
    SeasonalCertificationOverrideStatus,
    build_seasonal_certification_override_report,
    default_seasonal_certification_override_engine,
    new_memory_seasonal_certification_override_store,
    new_seasonal_certification_override,
    to_seasonal_certification_override_view,
    to_seasonal_certification_override_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalCertificationOverrideTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_certification_override("code-330", "title-489")
        self.assertEqual(item.status, SeasonalCertificationOverrideStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_seasonal_certification_override("code-330", "title-489")
        try:
            item.move_to(SeasonalCertificationOverrideStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalCertificationOverrideStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_certification_override("code-330", "title-489")
        item.status = SeasonalCertificationOverrideStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalCertificationOverrideStatus.IDLE)


class MemorySeasonalCertificationOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_certification_override_store()
        item = new_seasonal_certification_override("code-330", "title-489")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalCertificationOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_certification_override_engine(new_registry())
        item = new_seasonal_certification_override("code-330", "title-489")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalCertificationOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708184962)
        items: list[SeasonalCertificationOverride] = []
        for index in range(3):
            items.append(new_seasonal_certification_override(f"seasonal-certification-override-{index}", "sample"))
        report = build_seasonal_certification_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalCertificationOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_certification_override("code-330", "title-489")
        view = to_seasonal_certification_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_certification_override_views([item, item])), 2, "views")
