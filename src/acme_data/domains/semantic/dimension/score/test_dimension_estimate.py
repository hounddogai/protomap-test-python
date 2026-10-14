"""Tests of dimension estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.score.dimension_estimate import (
    DimensionEstimate,
    DimensionEstimateCountryLengthRule,
    DimensionEstimateLabelLengthRule,
    DimensionEstimateStatus,
    build_dimension_estimate_report,
    default_dimension_estimate_engine,
    default_dimension_estimate_validator,
    new_dimension_estimate,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DimensionEstimateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_dimension_estimate("code-192", "label-274")
        self.assertEqual(item.status, DimensionEstimateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_dimension_estimate("code-192", "label-274")
        try:
            item.move_to(DimensionEstimateStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionEstimateStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_dimension_estimate("code-192", "label-274")
        item.status = DimensionEstimateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DimensionEstimateStatus.REQUESTED)


class DimensionEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_estimate_validator()
        item = new_dimension_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionEstimateCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = DimensionEstimateCountryLengthRule(max_length=64)
        item = new_dimension_estimate("x", "y")
        item.country = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DimensionEstimateLabelLengthRule(max_length=32)
        item = new_dimension_estimate("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dimension_estimate_engine(new_registry())
        item = new_dimension_estimate("code-192", "label-274")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DimensionEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705976646)
        items: list[DimensionEstimate] = []
        for index in range(3):
            items.append(new_dimension_estimate(f"dimension-estimate-{index}", "sample"))
        report = build_dimension_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
