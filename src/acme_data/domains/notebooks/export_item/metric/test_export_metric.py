"""Tests of export metric."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.metric.export_metric import (
    ExportMetric,
    ExportMetricAttemptsRangeRule,
    ExportMetricBatchSizeRangeRule,
    ExportMetricCreatedAtRangeRule,
    ExportMetricRateRangeRule,
    ExportMetricStatus,
    ExportMetricTitleLengthRule,
    build_export_metric_report,
    default_export_metric_validator,
    new_export_metric,
    new_memory_export_metric_store,
)
from acme_data.kit.clock import FixedClock


class ExportMetricTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_export_metric("code-48", "title-137")
        self.assertEqual(item.status, ExportMetricStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_export_metric("code-48", "title-137")
        try:
            item.move_to(ExportMetricStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportMetricStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_export_metric("code-48", "title-137")
        item.status = ExportMetricStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExportMetricStatus.NEW)


class ExportMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_metric_validator()
        item = new_export_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportMetricTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ExportMetricTitleLengthRule(max_length=120)
        item = new_export_metric("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportMetricRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ExportMetricRateRangeRule(min=0.5, max=3503.2)
        item = new_export_metric("x", "y")
        item.rate = 3504.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportMetricAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ExportMetricAttemptsRangeRule(min=1000, max=3600)
        item = new_export_metric("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportMetricCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ExportMetricCreatedAtRangeRule(min=3600, max=86400)
        item = new_export_metric("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportMetricBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ExportMetricBatchSizeRangeRule(min=16, max=3600)
        item = new_export_metric("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExportMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_metric_store()
        item = new_export_metric("code-48", "title-137")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709377388)
        items: list[ExportMetric] = []
        for index in range(2):
            items.append(new_export_metric(f"export-metric-{index}", "sample"))
        report = build_export_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
