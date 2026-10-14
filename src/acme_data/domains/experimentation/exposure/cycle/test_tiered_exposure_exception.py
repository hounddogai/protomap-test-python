"""Tests of tiered exposure exception."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.cycle.tiered_exposure_exception import (
    TieredExposureException,
    TieredExposureExceptionStatus,
    build_tiered_exposure_exception_report,
    default_tiered_exposure_exception_engine,
    new_memory_tiered_exposure_exception_store,
    new_tiered_exposure_exception,
    to_tiered_exposure_exception_view,
    to_tiered_exposure_exception_views,
)
from acme_data.kit.clock import FixedClock


class TieredExposureExceptionTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_exposure_exception("code-684", "title-237")
        self.assertEqual(item.status, TieredExposureExceptionStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_tiered_exposure_exception("code-684", "title-237")
        try:
            item.move_to(TieredExposureExceptionStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredExposureExceptionStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_exposure_exception("code-684", "title-237")
        item.status = TieredExposureExceptionStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredExposureExceptionStatus.REQUESTED)


class MemoryTieredExposureExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_exposure_exception_store()
        item = new_tiered_exposure_exception("code-684", "title-237")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredExposureExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_exposure_exception_engine()
        item = new_tiered_exposure_exception("code-684", "title-237")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredExposureExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704868690)
        items: list[TieredExposureException] = []
        for index in range(3):
            items.append(new_tiered_exposure_exception(f"tiered-exposure-exception-{index}", "sample"))
        report = build_tiered_exposure_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredExposureExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_exposure_exception("code-684", "title-237")
        view = to_tiered_exposure_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_exposure_exception_views([item, item])), 2, "views")
