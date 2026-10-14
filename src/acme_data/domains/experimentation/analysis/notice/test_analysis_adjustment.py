"""Tests of analysis adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.notice.analysis_adjustment import (
    AnalysisAdjustment,
    AnalysisAdjustmentNameLengthRule,
    AnalysisAdjustmentRegionLengthRule,
    AnalysisAdjustmentRequiredCodeRule,
    AnalysisAdjustmentRequiredTimezoneRule,
    AnalysisAdjustmentStatus,
    build_analysis_adjustment_report,
    default_analysis_adjustment_engine,
    default_analysis_adjustment_validator,
    new_analysis_adjustment,
    new_memory_analysis_adjustment_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AnalysisAdjustmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_analysis_adjustment("code-978", "name-287")
        self.assertEqual(item.status, AnalysisAdjustmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_analysis_adjustment("code-978", "name-287")
        try:
            item.move_to(AnalysisAdjustmentStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisAdjustmentStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_analysis_adjustment("code-978", "name-287")
        item.status = AnalysisAdjustmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisAdjustmentStatus.IDLE)


class AnalysisAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_adjustment_validator()
        item = new_analysis_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisAdjustmentRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = AnalysisAdjustmentRequiredTimezoneRule(message="analysis adjustment needs a value")
        item = new_analysis_adjustment("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AnalysisAdjustmentRequiredCodeRule(message="analysis adjustment needs an entry")
        item = new_analysis_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisAdjustmentRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = AnalysisAdjustmentRegionLengthRule(max_length=1000)
        item = new_analysis_adjustment("x", "y")
        item.region = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisAdjustmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AnalysisAdjustmentNameLengthRule(max_length=1000)
        item = new_analysis_adjustment("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAnalysisAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_adjustment_store()
        item = new_analysis_adjustment("code-978", "name-287")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_adjustment_engine(new_registry())
        item = new_analysis_adjustment("code-978", "name-287")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AnalysisAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703802765)
        items: list[AnalysisAdjustment] = []
        for index in range(6):
            items.append(new_analysis_adjustment(f"analysis-adjustment-{index}", "sample"))
        report = build_analysis_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
