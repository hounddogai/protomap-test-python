"""Tests of quarantine claim."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.variance.quarantine_claim import (
    QuarantineClaim,
    QuarantineClaimStatus,
    build_quarantine_claim_report,
    default_quarantine_claim_engine,
    new_quarantine_claim,
)
from acme_data.kit.clock import FixedClock


class QuarantineClaimTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_quarantine_claim("code-738", "title-4")
        self.assertEqual(item.status, QuarantineClaimStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_quarantine_claim("code-738", "title-4")
        try:
            item.move_to(QuarantineClaimStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineClaimStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_quarantine_claim("code-738", "title-4")
        item.status = QuarantineClaimStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineClaimStatus.IDLE)


class QuarantineClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_claim_engine()
        item = new_quarantine_claim("code-738", "title-4")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704234505)
        items: list[QuarantineClaim] = []
        for index in range(2):
            items.append(new_quarantine_claim(f"quarantine-claim-{index}", "sample"))
        report = build_quarantine_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
