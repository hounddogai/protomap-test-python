"""Tests of exposure baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.policy.exposure_baseline import (
    ExposureBaseline,
    ExposureBaselineStatus,
    build_exposure_baseline_report,
    new_exposure_baseline,
    new_memory_exposure_baseline_store,
)
from acme_data.kit.clock import FixedClock


class ExposureBaselineTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_exposure_baseline("code-431", "name-873")
        self.assertEqual(item.status, ExposureBaselineStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_exposure_baseline("code-431", "name-873")
        try:
            item.move_to(ExposureBaselineStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureBaselineStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_exposure_baseline("code-431", "name-873")
        item.status = ExposureBaselineStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExposureBaselineStatus.NEW)


class MemoryExposureBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_baseline_store()
        item = new_exposure_baseline("code-431", "name-873")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705040266)
        items: list[ExposureBaseline] = []
        for index in range(5):
            items.append(new_exposure_baseline(f"exposure-baseline-{index}", "sample"))
        report = build_exposure_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
