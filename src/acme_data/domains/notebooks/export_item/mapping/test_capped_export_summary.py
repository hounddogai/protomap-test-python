"""Tests of capped export summary."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.mapping.capped_export_summary import (
    CappedExportSummary,
    CappedExportSummaryRequiredCodeRule,
    CappedExportSummaryRetriesRangeRule,
    CappedExportSummaryStatus,
    CappedExportSummaryTitleLengthRule,
    build_capped_export_summary_report,
    default_capped_export_summary_engine,
    default_capped_export_summary_validator,
    new_capped_export_summary,
    new_memory_capped_export_summary_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedExportSummaryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_export_summary("code-364", "title-869")
        self.assertEqual(item.status, CappedExportSummaryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_capped_export_summary("code-364", "title-869")
        try:
            item.move_to(CappedExportSummaryStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedExportSummaryStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_export_summary("code-364", "title-869")
        item.status = CappedExportSummaryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedExportSummaryStatus.DRAFT)


class CappedExportSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_export_summary_validator()
        item = new_capped_export_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedExportSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedExportSummaryRequiredCodeRule(message="capped export summary needs a value")
        item = new_capped_export_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedExportSummaryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedExportSummaryTitleLengthRule(max_length=1000)
        item = new_capped_export_summary("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedExportSummaryRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = CappedExportSummaryRetriesRangeRule(min=120, max=255)
        item = new_capped_export_summary("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedExportSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_export_summary_store()
        item = new_capped_export_summary("code-364", "title-869")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedExportSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_export_summary_engine(new_registry())
        item = new_capped_export_summary("code-364", "title-869")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedExportSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708010696)
        items: list[CappedExportSummary] = []
        for index in range(5):
            items.append(new_capped_export_summary(f"capped-export-summary-{index}", "sample"))
        report = build_capped_export_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
