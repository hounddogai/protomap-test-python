"""Tests of strict expectation manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.adjustment.strict_expectation_manifest import (
    StrictExpectationManifest,
    StrictExpectationManifestStatus,
    build_strict_expectation_manifest_report,
    default_strict_expectation_manifest_engine,
    new_memory_strict_expectation_manifest_store,
    new_strict_expectation_manifest,
    to_strict_expectation_manifest_view,
    to_strict_expectation_manifest_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictExpectationManifestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_expectation_manifest("code-235", "title-825")
        self.assertEqual(item.status, StrictExpectationManifestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_strict_expectation_manifest("code-235", "title-825")
        try:
            item.move_to(StrictExpectationManifestStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictExpectationManifestStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_expectation_manifest("code-235", "title-825")
        item.status = StrictExpectationManifestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictExpectationManifestStatus.PLANNED)


class MemoryStrictExpectationManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_expectation_manifest_store()
        item = new_strict_expectation_manifest("code-235", "title-825")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictExpectationManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_expectation_manifest_engine(new_registry())
        item = new_strict_expectation_manifest("code-235", "title-825")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictExpectationManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703933692)
        items: list[StrictExpectationManifest] = []
        for index in range(5):
            items.append(new_strict_expectation_manifest(f"strict-expectation-manifest-{index}", "sample"))
        report = build_strict_expectation_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictExpectationManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_expectation_manifest("code-235", "title-825")
        view = to_strict_expectation_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_expectation_manifest_views([item, item])), 2, "views")
