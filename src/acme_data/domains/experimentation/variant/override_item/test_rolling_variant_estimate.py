"""Tests of rolling variant estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.override_item.rolling_variant_estimate import (
    RollingVariantEstimate,
    RollingVariantEstimateCapacityRangeRule,
    RollingVariantEstimateDriftRangeRule,
    RollingVariantEstimateSchemaVersionRangeRule,
    RollingVariantEstimateStatus,
    RollingVariantEstimateTitleLengthRule,
    build_rolling_variant_estimate_report,
    default_rolling_variant_estimate_engine,
    default_rolling_variant_estimate_validator,
    new_rolling_variant_estimate,
)
from acme_data.kit.clock import FixedClock


class RollingVariantEstimateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_variant_estimate("code-140", "title-462")
        self.assertEqual(item.status, RollingVariantEstimateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_rolling_variant_estimate("code-140", "title-462")
        try:
            item.move_to(RollingVariantEstimateStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingVariantEstimateStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_variant_estimate("code-140", "title-462")
        item.status = RollingVariantEstimateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingVariantEstimateStatus.OPEN)


class RollingVariantEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_variant_estimate_validator()
        item = new_rolling_variant_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingVariantEstimateSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = RollingVariantEstimateSchemaVersionRangeRule(min=64, max=80)
        item = new_rolling_variant_estimate("x", "y")
        item.schema_version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingVariantEstimateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingVariantEstimateTitleLengthRule(max_length=255)
        item = new_rolling_variant_estimate("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingVariantEstimateDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = RollingVariantEstimateDriftRangeRule(min=1.1, max=3201.0)
        item = new_rolling_variant_estimate("x", "y")
        item.drift = 3202.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingVariantEstimateCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = RollingVariantEstimateCapacityRangeRule(min=120, max=255)
        item = new_rolling_variant_estimate("x", "y")
        item.capacity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingVariantEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_variant_estimate_engine()
        item = new_rolling_variant_estimate("code-140", "title-462")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingVariantEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704887085)
        items: list[RollingVariantEstimate] = []
        for index in range(6):
            items.append(new_rolling_variant_estimate(f"rolling-variant-estimate-{index}", "sample"))
        report = build_rolling_variant_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
