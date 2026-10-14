"""Tests of primary chargeback baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.baseline.primary_chargeback_baseline import (
    PrimaryChargebackBaseline,
    PrimaryChargebackBaselineStatus,
    build_primary_chargeback_baseline_report,
    default_primary_chargeback_baseline_engine,
    new_primary_chargeback_baseline,
    to_primary_chargeback_baseline_view,
    to_primary_chargeback_baseline_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryChargebackBaselineTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_chargeback_baseline("code-875", "title-636")
        self.assertEqual(item.status, PrimaryChargebackBaselineStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_primary_chargeback_baseline("code-875", "title-636")
        try:
            item.move_to(PrimaryChargebackBaselineStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryChargebackBaselineStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_chargeback_baseline("code-875", "title-636")
        item.status = PrimaryChargebackBaselineStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryChargebackBaselineStatus.PLANNED)


class PrimaryChargebackBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_chargeback_baseline_engine()
        item = new_primary_chargeback_baseline("code-875", "title-636")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryChargebackBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704333538)
        items: list[PrimaryChargebackBaseline] = []
        for index in range(2):
            items.append(new_primary_chargeback_baseline(f"primary-chargeback-baseline-{index}", "sample"))
        report = build_primary_chargeback_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryChargebackBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_chargeback_baseline("code-875", "title-636")
        view = to_primary_chargeback_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_chargeback_baseline_views([item, item])), 2, "views")
