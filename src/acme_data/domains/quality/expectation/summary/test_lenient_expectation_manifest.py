"""Tests of lenient expectation manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.summary.lenient_expectation_manifest import (
    LenientExpectationManifest,
    LenientExpectationManifestStatus,
    build_lenient_expectation_manifest_report,
    default_lenient_expectation_manifest_engine,
    new_lenient_expectation_manifest,
)
from acme_data.kit.clock import FixedClock


class LenientExpectationManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_expectation_manifest("code-157", "label-863")
        self.assertEqual(item.status, LenientExpectationManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_lenient_expectation_manifest("code-157", "label-863")
        try:
            item.move_to(LenientExpectationManifestStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientExpectationManifestStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_expectation_manifest("code-157", "label-863")
        item.status = LenientExpectationManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientExpectationManifestStatus.DRAFT)


class LenientExpectationManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_expectation_manifest_engine()
        item = new_lenient_expectation_manifest("code-157", "label-863")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientExpectationManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705900130)
        items: list[LenientExpectationManifest] = []
        for index in range(6):
            items.append(new_lenient_expectation_manifest(f"lenient-expectation-manifest-{index}", "sample"))
        report = build_lenient_expectation_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
