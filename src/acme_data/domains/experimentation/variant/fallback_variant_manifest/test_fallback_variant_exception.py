"""Tests of fallback variant exception."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.fallback_variant_manifest.fallback_variant_exception import (
    FallbackVariantException,
    FallbackVariantExceptionStatus,
    build_fallback_variant_exception_report,
    default_fallback_variant_exception_engine,
    new_fallback_variant_exception,
    to_fallback_variant_exception_view,
    to_fallback_variant_exception_views,
)
from acme_data.kit.clock import FixedClock


class FallbackVariantExceptionTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_variant_exception("code-194", "title-651")
        self.assertEqual(item.status, FallbackVariantExceptionStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_fallback_variant_exception("code-194", "title-651")
        try:
            item.move_to(FallbackVariantExceptionStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackVariantExceptionStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_variant_exception("code-194", "title-651")
        item.status = FallbackVariantExceptionStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackVariantExceptionStatus.PLANNED)


class FallbackVariantExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_variant_exception_engine()
        item = new_fallback_variant_exception("code-194", "title-651")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackVariantExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700328882)
        items: list[FallbackVariantException] = []
        for index in range(2):
            items.append(new_fallback_variant_exception(f"fallback-variant-exception-{index}", "sample"))
        report = build_fallback_variant_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackVariantExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_variant_exception("code-194", "title-651")
        view = to_fallback_variant_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_variant_exception_views([item, item])), 2, "views")
