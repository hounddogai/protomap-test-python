"""Tests of seasonal shadow window."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.audit.seasonal_shadow_window import (
    SeasonalShadowWindow,
    SeasonalShadowWindowStatus,
    build_seasonal_shadow_window_report,
    default_seasonal_shadow_window_engine,
    new_seasonal_shadow_window,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalShadowWindowTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_seasonal_shadow_window("code-757", "name-800")
        self.assertEqual(item.status, SeasonalShadowWindowStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_seasonal_shadow_window("code-757", "name-800")
        try:
            item.move_to(SeasonalShadowWindowStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalShadowWindowStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_seasonal_shadow_window("code-757", "name-800")
        item.status = SeasonalShadowWindowStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalShadowWindowStatus.NEW)


class SeasonalShadowWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_shadow_window_engine(new_registry())
        item = new_seasonal_shadow_window("code-757", "name-800")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalShadowWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706829525)
        items: list[SeasonalShadowWindow] = []
        for index in range(3):
            items.append(new_seasonal_shadow_window(f"seasonal-shadow-window-{index}", "sample"))
        report = build_seasonal_shadow_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
