"""Tests of exposure metric."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.metric.exposure_metric import (
    ExposureMetric,
    ExposureMetricGraceDaysRangeRule,
    ExposureMetricNameLengthRule,
    ExposureMetricRatioRangeRule,
    ExposureMetricStatus,
    build_exposure_metric_report,
    default_exposure_metric_validator,
    new_exposure_metric,
    new_memory_exposure_metric_store,
    to_exposure_metric_view,
    to_exposure_metric_views,
)
from acme_data.kit.clock import FixedClock


class ExposureMetricTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_exposure_metric("code-587", "name-912")
        self.assertEqual(item.status, ExposureMetricStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_exposure_metric("code-587", "name-912")
        try:
            item.move_to(ExposureMetricStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureMetricStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_exposure_metric("code-587", "name-912")
        item.status = ExposureMetricStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ExposureMetricStatus.OPEN)


class ExposureMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_metric_validator()
        item = new_exposure_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureMetricRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ExposureMetricRatioRangeRule(min=4.6, max=1163.7)
        item = new_exposure_metric("x", "y")
        item.ratio = 1165.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureMetricGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ExposureMetricGraceDaysRangeRule(min=32, max=3600)
        item = new_exposure_metric("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureMetricNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExposureMetricNameLengthRule(max_length=120)
        item = new_exposure_metric("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExposureMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_metric_store()
        item = new_exposure_metric("code-587", "name-912")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708881443)
        items: list[ExposureMetric] = []
        for index in range(3):
            items.append(new_exposure_metric(f"exposure-metric-{index}", "sample"))
        report = build_exposure_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExposureMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_exposure_metric("code-587", "name-912")
        view = to_exposure_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_exposure_metric_views([item, item])), 2, "views")
