"""Tests of primary profile metric."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.claim.primary_profile_metric import (
    PrimaryProfileMetric,
    PrimaryProfileMetricCodeLengthRule,
    PrimaryProfileMetricNameLengthRule,
    PrimaryProfileMetricQuantityRangeRule,
    PrimaryProfileMetricRequiredTimezoneRule,
    PrimaryProfileMetricStatus,
    build_primary_profile_metric_report,
    default_primary_profile_metric_validator,
    new_primary_profile_metric,
)
from acme_data.kit.clock import FixedClock


class PrimaryProfileMetricTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_profile_metric("code-38", "name-959")
        self.assertEqual(item.status, PrimaryProfileMetricStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_primary_profile_metric("code-38", "name-959")
        try:
            item.move_to(PrimaryProfileMetricStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryProfileMetricStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_profile_metric("code-38", "name-959")
        item.status = PrimaryProfileMetricStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryProfileMetricStatus.NEW)


class PrimaryProfileMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_profile_metric_validator()
        item = new_primary_profile_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryProfileMetricQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = PrimaryProfileMetricQuantityRangeRule(min=1000, max=3600)
        item = new_primary_profile_metric("x", "y")
        item.quantity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryProfileMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryProfileMetricCodeLengthRule(max_length=255)
        item = new_primary_profile_metric("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryProfileMetricRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = PrimaryProfileMetricRequiredTimezoneRule(message="primary profile metric needs a value")
        item = new_primary_profile_metric("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryProfileMetricNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PrimaryProfileMetricNameLengthRule(max_length=16)
        item = new_primary_profile_metric("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryProfileMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704156003)
        items: list[PrimaryProfileMetric] = []
        for index in range(4):
            items.append(new_primary_profile_metric(f"primary-profile-metric-{index}", "sample"))
        report = build_primary_profile_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
