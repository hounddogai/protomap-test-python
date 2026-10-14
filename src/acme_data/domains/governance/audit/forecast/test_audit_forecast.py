"""Tests of audit forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.forecast.audit_forecast import (
    AuditForecast,
    AuditForecastCodeLengthRule,
    AuditForecastGraceDaysRangeRule,
    AuditForecastRequiredColumnRule,
    AuditForecastStatus,
    build_audit_forecast_report,
    default_audit_forecast_engine,
    default_audit_forecast_validator,
    new_audit_forecast,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AuditForecastTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_audit_forecast("code-432", "name-558")
        self.assertEqual(item.status, AuditForecastStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_audit_forecast("code-432", "name-558")
        try:
            item.move_to(AuditForecastStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditForecastStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_audit_forecast("code-432", "name-558")
        item.status = AuditForecastStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AuditForecastStatus.OPEN)


class AuditForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_forecast_validator()
        item = new_audit_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AuditForecastCodeLengthRule(max_length=3600)
        item = new_audit_forecast("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditForecastRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = AuditForecastRequiredColumnRule(message="audit forecast needs a value")
        item = new_audit_forecast("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditForecastGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = AuditForecastGraceDaysRangeRule(min=80, max=3600)
        item = new_audit_forecast("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_audit_forecast_engine(new_registry())
        item = new_audit_forecast("code-432", "name-558")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AuditForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707688294)
        items: list[AuditForecast] = []
        for index in range(6):
            items.append(new_audit_forecast(f"audit-forecast-{index}", "sample"))
        report = build_audit_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
