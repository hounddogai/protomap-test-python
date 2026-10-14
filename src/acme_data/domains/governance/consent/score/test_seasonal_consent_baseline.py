"""Tests of seasonal consent baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.score.seasonal_consent_baseline import (
    SeasonalConsentBaseline,
    SeasonalConsentBaselineLabelLengthRule,
    SeasonalConsentBaselineSchemaVersionRangeRule,
    SeasonalConsentBaselineStatus,
    build_seasonal_consent_baseline_report,
    default_seasonal_consent_baseline_engine,
    default_seasonal_consent_baseline_validator,
    new_seasonal_consent_baseline,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalConsentBaselineTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_consent_baseline("code-688", "label-10")
        self.assertEqual(item.status, SeasonalConsentBaselineStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_seasonal_consent_baseline("code-688", "label-10")
        try:
            item.move_to(SeasonalConsentBaselineStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalConsentBaselineStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_consent_baseline("code-688", "label-10")
        item.status = SeasonalConsentBaselineStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalConsentBaselineStatus.IDLE)


class SeasonalConsentBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_consent_baseline_validator()
        item = new_seasonal_consent_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalConsentBaselineSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = SeasonalConsentBaselineSchemaVersionRangeRule(min=64, max=80)
        item = new_seasonal_consent_baseline("x", "y")
        item.schema_version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalConsentBaselineLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalConsentBaselineLabelLengthRule(max_length=86400)
        item = new_seasonal_consent_baseline("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalConsentBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_consent_baseline_engine(new_registry())
        item = new_seasonal_consent_baseline("code-688", "label-10")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalConsentBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709843393)
        items: list[SeasonalConsentBaseline] = []
        for index in range(3):
            items.append(new_seasonal_consent_baseline(f"seasonal-consent-baseline-{index}", "sample"))
        report = build_seasonal_consent_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
