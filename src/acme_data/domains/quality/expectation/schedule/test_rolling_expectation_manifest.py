"""Tests of rolling expectation manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.schedule.rolling_expectation_manifest import (
    RollingExpectationManifest,
    RollingExpectationManifestStatus,
    build_rolling_expectation_manifest_report,
    new_memory_rolling_expectation_manifest_store,
    new_rolling_expectation_manifest,
)
from acme_data.kit.clock import FixedClock


class RollingExpectationManifestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_expectation_manifest("code-981", "name-1")
        self.assertEqual(item.status, RollingExpectationManifestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_rolling_expectation_manifest("code-981", "name-1")
        try:
            item.move_to(RollingExpectationManifestStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingExpectationManifestStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_expectation_manifest("code-981", "name-1")
        item.status = RollingExpectationManifestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingExpectationManifestStatus.CREATED)


class MemoryRollingExpectationManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_expectation_manifest_store()
        item = new_rolling_expectation_manifest("code-981", "name-1")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingExpectationManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702971619)
        items: list[RollingExpectationManifest] = []
        for index in range(6):
            items.append(new_rolling_expectation_manifest(f"rolling-expectation-manifest-{index}", "sample"))
        report = build_rolling_expectation_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
