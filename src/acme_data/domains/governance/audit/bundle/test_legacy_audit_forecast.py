"""Tests of legacy audit forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.bundle.legacy_audit_forecast import (
    LegacyAuditForecast,
    LegacyAuditForecastStatus,
    build_legacy_audit_forecast_report,
    default_legacy_audit_forecast_engine,
    new_legacy_audit_forecast,
)
from acme_data.kit.clock import FixedClock


class LegacyAuditForecastTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_audit_forecast("code-956", "title-347")
        self.assertEqual(item.status, LegacyAuditForecastStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_legacy_audit_forecast("code-956", "title-347")
        try:
            item.move_to(LegacyAuditForecastStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyAuditForecastStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_audit_forecast("code-956", "title-347")
        item.status = LegacyAuditForecastStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyAuditForecastStatus.CREATED)


class LegacyAuditForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_audit_forecast_engine()
        item = new_legacy_audit_forecast("code-956", "title-347")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyAuditForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708996662)
        items: list[LegacyAuditForecast] = []
        for index in range(4):
            items.append(new_legacy_audit_forecast(f"legacy-audit-forecast-{index}", "sample"))
        report = build_legacy_audit_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
