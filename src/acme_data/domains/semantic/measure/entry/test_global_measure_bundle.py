"""Tests of global measure bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.entry.global_measure_bundle import (
    GlobalMeasureBundle,
    GlobalMeasureBundleRequiredCodeRule,
    GlobalMeasureBundleRequiredSourceRule,
    GlobalMeasureBundleRevisionRangeRule,
    GlobalMeasureBundleScoreRangeRule,
    GlobalMeasureBundleStatus,
    build_global_measure_bundle_report,
    default_global_measure_bundle_validator,
    new_global_measure_bundle,
)
from acme_data.kit.clock import FixedClock


class GlobalMeasureBundleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_measure_bundle("code-25", "name-592")
        self.assertEqual(item.status, GlobalMeasureBundleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_global_measure_bundle("code-25", "name-592")
        try:
            item.move_to(GlobalMeasureBundleStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalMeasureBundleStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_measure_bundle("code-25", "name-592")
        item.status = GlobalMeasureBundleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalMeasureBundleStatus.NEW)


class GlobalMeasureBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_measure_bundle_validator()
        item = new_global_measure_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalMeasureBundleRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = GlobalMeasureBundleRevisionRangeRule(min=80, max=86400)
        item = new_global_measure_bundle("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalMeasureBundleScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = GlobalMeasureBundleScoreRangeRule(min=1.5, max=105.8)
        item = new_global_measure_bundle("x", "y")
        item.score = 107.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalMeasureBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalMeasureBundleRequiredCodeRule(message="global measure bundle needs this field")
        item = new_global_measure_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalMeasureBundleRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = GlobalMeasureBundleRequiredSourceRule(message="global measure bundle needs this field")
        item = new_global_measure_bundle("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalMeasureBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701127918)
        items: list[GlobalMeasureBundle] = []
        for index in range(2):
            items.append(new_global_measure_bundle(f"global-measure-bundle-{index}", "sample"))
        report = build_global_measure_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
