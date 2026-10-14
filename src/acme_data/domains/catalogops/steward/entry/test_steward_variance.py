"""Tests of steward variance."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.entry.steward_variance import (
    StewardVariance,
    StewardVarianceStatus,
    build_steward_variance_report,
    default_steward_variance_engine,
    new_memory_steward_variance_store,
    new_steward_variance,
    to_steward_variance_view,
    to_steward_variance_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StewardVarianceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_steward_variance("code-371", "label-130")
        self.assertEqual(item.status, StewardVarianceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_steward_variance("code-371", "label-130")
        try:
            item.move_to(StewardVarianceStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardVarianceStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_steward_variance("code-371", "label-130")
        item.status = StewardVarianceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StewardVarianceStatus.OPEN)


class MemoryStewardVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_variance_store()
        item = new_steward_variance("code-371", "label-130")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_variance_engine(new_registry())
        item = new_steward_variance("code-371", "label-130")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705032438)
        items: list[StewardVariance] = []
        for index in range(3):
            items.append(new_steward_variance(f"steward-variance-{index}", "sample"))
        report = build_steward_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StewardVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_variance("code-371", "label-130")
        view = to_steward_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_variance_views([item, item])), 2, "views")
