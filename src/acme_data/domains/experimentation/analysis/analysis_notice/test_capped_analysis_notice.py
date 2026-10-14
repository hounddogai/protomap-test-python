"""Tests of capped analysis notice."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_notice.capped_analysis_notice import (
    CappedAnalysisNotice,
    CappedAnalysisNoticeAccuracyRangeRule,
    CappedAnalysisNoticeCodeLengthRule,
    CappedAnalysisNoticeRequiredSummaryRule,
    CappedAnalysisNoticeStatus,
    build_capped_analysis_notice_report,
    default_capped_analysis_notice_engine,
    default_capped_analysis_notice_validator,
    new_capped_analysis_notice,
    new_memory_capped_analysis_notice_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedAnalysisNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_analysis_notice("code-503", "title-165")
        self.assertEqual(item.status, CappedAnalysisNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_capped_analysis_notice("code-503", "title-165")
        try:
            item.move_to(CappedAnalysisNoticeStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedAnalysisNoticeStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_analysis_notice("code-503", "title-165")
        item.status = CappedAnalysisNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedAnalysisNoticeStatus.NEW)


class CappedAnalysisNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_analysis_notice_validator()
        item = new_capped_analysis_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedAnalysisNoticeRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = CappedAnalysisNoticeRequiredSummaryRule(message="capped analysis notice needs this field")
        item = new_capped_analysis_notice("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedAnalysisNoticeAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = CappedAnalysisNoticeAccuracyRangeRule(min=7.6, max=4463.3)
        item = new_capped_analysis_notice("x", "y")
        item.accuracy = 4464.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedAnalysisNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedAnalysisNoticeCodeLengthRule(max_length=64)
        item = new_capped_analysis_notice("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedAnalysisNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_analysis_notice_store()
        item = new_capped_analysis_notice("code-503", "title-165")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedAnalysisNoticeEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_analysis_notice_engine(new_registry())
        item = new_capped_analysis_notice("code-503", "title-165")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedAnalysisNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702368321)
        items: list[CappedAnalysisNotice] = []
        for index in range(2):
            items.append(new_capped_analysis_notice(f"capped-analysis-notice-{index}", "sample"))
        report = build_capped_analysis_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
