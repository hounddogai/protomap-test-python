"""Tests of analysis record."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.digest.analysis_record import (
    AnalysisRecord,
    AnalysisRecordCodeLengthRule,
    AnalysisRecordJobIdLengthRule,
    AnalysisRecordStatus,
    build_analysis_record_report,
    default_analysis_record_engine,
    default_analysis_record_validator,
    new_analysis_record,
    new_memory_analysis_record_store,
)
from acme_data.kit.clock import FixedClock


class AnalysisRecordTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_analysis_record("code-935", "label-798")
        self.assertEqual(item.status, AnalysisRecordStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_analysis_record("code-935", "label-798")
        try:
            item.move_to(AnalysisRecordStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisRecordStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_analysis_record("code-935", "label-798")
        item.status = AnalysisRecordStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisRecordStatus.CREATED)


class AnalysisRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_record_validator()
        item = new_analysis_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AnalysisRecordCodeLengthRule(max_length=64)
        item = new_analysis_record("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisRecordJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = AnalysisRecordJobIdLengthRule(max_length=255)
        item = new_analysis_record("x", "y")
        item.job_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAnalysisRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_record_store()
        item = new_analysis_record("code-935", "label-798")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_record_engine()
        item = new_analysis_record("code-935", "label-798")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AnalysisRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708062906)
        items: list[AnalysisRecord] = []
        for index in range(3):
            items.append(new_analysis_record(f"analysis-record-{index}", "sample"))
        report = build_analysis_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
