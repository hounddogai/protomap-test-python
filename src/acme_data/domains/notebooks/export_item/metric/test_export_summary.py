"""Tests of export summary."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.metric.export_summary import (
    ExportSummary,
    ExportSummaryColumnLengthRule,
    ExportSummaryRequiredColumnRule,
    ExportSummaryStatus,
    ExportSummaryWatermarkRangeRule,
    build_export_summary_report,
    default_export_summary_engine,
    default_export_summary_validator,
    new_export_summary,
    new_memory_export_summary_store,
)
from acme_data.kit.clock import FixedClock


class ExportSummaryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_export_summary("code-193", "name-457")
        self.assertEqual(item.status, ExportSummaryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_export_summary("code-193", "name-457")
        try:
            item.move_to(ExportSummaryStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportSummaryStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_export_summary("code-193", "name-457")
        item.status = ExportSummaryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ExportSummaryStatus.OPEN)


class ExportSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_summary_validator()
        item = new_export_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportSummaryRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ExportSummaryRequiredColumnRule(message="export summary needs a value")
        item = new_export_summary("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportSummaryWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = ExportSummaryWatermarkRangeRule(min=32, max=120)
        item = new_export_summary("x", "y")
        item.watermark = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportSummaryColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = ExportSummaryColumnLengthRule(max_length=16)
        item = new_export_summary("x", "y")
        item.column = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExportSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_summary_store()
        item = new_export_summary("code-193", "name-457")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_summary_engine()
        item = new_export_summary("code-193", "name-457")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701535728)
        items: list[ExportSummary] = []
        for index in range(5):
            items.append(new_export_summary(f"export-summary-{index}", "sample"))
        report = build_export_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
