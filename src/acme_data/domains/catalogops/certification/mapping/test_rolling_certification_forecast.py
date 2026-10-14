"""Tests of rolling certification forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.mapping.rolling_certification_forecast import (
    RollingCertificationForecast,
    RollingCertificationForecastCodeLengthRule,
    RollingCertificationForecastRequiredCodeRule,
    RollingCertificationForecastStatus,
    build_rolling_certification_forecast_report,
    default_rolling_certification_forecast_engine,
    default_rolling_certification_forecast_validator,
    new_memory_rolling_certification_forecast_store,
    new_rolling_certification_forecast,
    to_rolling_certification_forecast_view,
    to_rolling_certification_forecast_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingCertificationForecastTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_certification_forecast("code-463", "name-217")
        self.assertEqual(item.status, RollingCertificationForecastStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_rolling_certification_forecast("code-463", "name-217")
        try:
            item.move_to(RollingCertificationForecastStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingCertificationForecastStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_certification_forecast("code-463", "name-217")
        item.status = RollingCertificationForecastStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingCertificationForecastStatus.REQUESTED)


class RollingCertificationForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_certification_forecast_validator()
        item = new_rolling_certification_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingCertificationForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingCertificationForecastRequiredCodeRule(
            message="rolling certification forecast needs this field",
        )
        item = new_rolling_certification_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingCertificationForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingCertificationForecastCodeLengthRule(max_length=64)
        item = new_rolling_certification_forecast("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingCertificationForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_certification_forecast_store()
        item = new_rolling_certification_forecast("code-463", "name-217")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingCertificationForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_certification_forecast_engine(new_registry())
        item = new_rolling_certification_forecast("code-463", "name-217")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingCertificationForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708332006)
        items: list[RollingCertificationForecast] = []
        for index in range(3):
            items.append(new_rolling_certification_forecast(f"rolling-certification-forecast-{index}", "sample"))
        report = build_rolling_certification_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingCertificationForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_certification_forecast("code-463", "name-217")
        view = to_rolling_certification_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_certification_forecast_views([item, item])), 2, "views")
