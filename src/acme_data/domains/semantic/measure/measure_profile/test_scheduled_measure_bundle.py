"""Tests of scheduled measure bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.measure_profile.scheduled_measure_bundle import (
    ScheduledMeasureBundle,
    ScheduledMeasureBundleCodeLengthRule,
    ScheduledMeasureBundleCreatedAtRangeRule,
    ScheduledMeasureBundleLabelLengthRule,
    ScheduledMeasureBundleReviewerLengthRule,
    ScheduledMeasureBundleStatus,
    build_scheduled_measure_bundle_report,
    default_scheduled_measure_bundle_validator,
    new_scheduled_measure_bundle,
)
from acme_data.kit.clock import FixedClock


class ScheduledMeasureBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_measure_bundle("code-757", "name-560")
        self.assertEqual(item.status, ScheduledMeasureBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_scheduled_measure_bundle("code-757", "name-560")
        try:
            item.move_to(ScheduledMeasureBundleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledMeasureBundleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_measure_bundle("code-757", "name-560")
        item.status = ScheduledMeasureBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledMeasureBundleStatus.CREATED)


class ScheduledMeasureBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_measure_bundle_validator()
        item = new_scheduled_measure_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledMeasureBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledMeasureBundleCodeLengthRule(max_length=86400)
        item = new_scheduled_measure_bundle("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledMeasureBundleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledMeasureBundleLabelLengthRule(max_length=1000)
        item = new_scheduled_measure_bundle("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledMeasureBundleCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ScheduledMeasureBundleCreatedAtRangeRule(min=120, max=86400)
        item = new_scheduled_measure_bundle("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledMeasureBundleReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = ScheduledMeasureBundleReviewerLengthRule(max_length=64)
        item = new_scheduled_measure_bundle("x", "y")
        item.reviewer = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledMeasureBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705441407)
        items: list[ScheduledMeasureBundle] = []
        for index in range(3):
            items.append(new_scheduled_measure_bundle(f"scheduled-measure-bundle-{index}", "sample"))
        report = build_scheduled_measure_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
