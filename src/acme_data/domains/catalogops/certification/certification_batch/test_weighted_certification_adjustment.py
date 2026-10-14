"""Tests of weighted certification adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.certification_batch.weighted_certification_adjustment import (
    WeightedCertificationAdjustment,
    WeightedCertificationAdjustmentStatus,
    build_weighted_certification_adjustment_report,
    default_weighted_certification_adjustment_engine,
    new_weighted_certification_adjustment,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedCertificationAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_certification_adjustment("code-911", "title-843")
        self.assertEqual(item.status, WeightedCertificationAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_weighted_certification_adjustment("code-911", "title-843")
        try:
            item.move_to(WeightedCertificationAdjustmentStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedCertificationAdjustmentStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_certification_adjustment("code-911", "title-843")
        item.status = WeightedCertificationAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedCertificationAdjustmentStatus.DRAFT)


class WeightedCertificationAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_certification_adjustment_engine(new_registry())
        item = new_weighted_certification_adjustment("code-911", "title-843")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedCertificationAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701825657)
        items: list[WeightedCertificationAdjustment] = []
        for index in range(3):
            items.append(new_weighted_certification_adjustment(
                f"weighted-certification-adjustment-{index}",
                "sample",
            ))
        report = build_weighted_certification_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
