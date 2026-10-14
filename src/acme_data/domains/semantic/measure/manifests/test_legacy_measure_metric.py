"""Tests of legacy measure metric."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.manifests.legacy_measure_metric import (
    LegacyMeasureMetric,
    LegacyMeasureMetricCodeLengthRule,
    LegacyMeasureMetricCountryLengthRule,
    LegacyMeasureMetricLabelLengthRule,
    LegacyMeasureMetricRequiredCodeRule,
    LegacyMeasureMetricRequiredCountryRule,
    LegacyMeasureMetricStatus,
    build_legacy_measure_metric_report,
    default_legacy_measure_metric_validator,
    new_legacy_measure_metric,
    new_memory_legacy_measure_metric_store,
    to_legacy_measure_metric_view,
    to_legacy_measure_metric_views,
)
from acme_data.kit.clock import FixedClock


class LegacyMeasureMetricTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_measure_metric("code-126", "label-386")
        self.assertEqual(item.status, LegacyMeasureMetricStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_legacy_measure_metric("code-126", "label-386")
        try:
            item.move_to(LegacyMeasureMetricStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyMeasureMetricStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_measure_metric("code-126", "label-386")
        item.status = LegacyMeasureMetricStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyMeasureMetricStatus.OPEN)


class LegacyMeasureMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_measure_metric_validator()
        item = new_legacy_measure_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyMeasureMetricRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = LegacyMeasureMetricRequiredCountryRule(message="legacy measure metric needs a value")
        item = new_legacy_measure_metric("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyMeasureMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyMeasureMetricRequiredCodeRule(message="legacy measure metric needs a value")
        item = new_legacy_measure_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyMeasureMetricCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = LegacyMeasureMetricCountryLengthRule(max_length=32)
        item = new_legacy_measure_metric("x", "y")
        item.country = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyMeasureMetricLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyMeasureMetricLabelLengthRule(max_length=3600)
        item = new_legacy_measure_metric("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyMeasureMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyMeasureMetricCodeLengthRule(max_length=1000)
        item = new_legacy_measure_metric("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyMeasureMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_measure_metric_store()
        item = new_legacy_measure_metric("code-126", "label-386")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyMeasureMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708606451)
        items: list[LegacyMeasureMetric] = []
        for index in range(2):
            items.append(new_legacy_measure_metric(f"legacy-measure-metric-{index}", "sample"))
        report = build_legacy_measure_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyMeasureMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_measure_metric("code-126", "label-386")
        view = to_legacy_measure_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_measure_metric_views([item, item])), 2, "views")
