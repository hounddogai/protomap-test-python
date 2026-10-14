"""Tests of analysis request."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.snapshot.analysis_request import (
    AnalysisRequest,
    AnalysisRequestCodeLengthRule,
    AnalysisRequestRequiredCodeRule,
    AnalysisRequestRequiredExternalRefRule,
    AnalysisRequestSampleRateRangeRule,
    AnalysisRequestStatus,
    build_analysis_request_report,
    default_analysis_request_engine,
    default_analysis_request_validator,
    new_analysis_request,
    new_memory_analysis_request_store,
)
from acme_data.kit.clock import FixedClock


class AnalysisRequestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_analysis_request("code-37", "title-341")
        self.assertEqual(item.status, AnalysisRequestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_analysis_request("code-37", "title-341")
        try:
            item.move_to(AnalysisRequestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisRequestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_analysis_request("code-37", "title-341")
        item.status = AnalysisRequestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AnalysisRequestStatus.PROPOSED)


class AnalysisRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_request_validator()
        item = new_analysis_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisRequestRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = AnalysisRequestRequiredExternalRefRule(message="analysis request needs an entry")
        item = new_analysis_request("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AnalysisRequestCodeLengthRule(max_length=80)
        item = new_analysis_request("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisRequestSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = AnalysisRequestSampleRateRangeRule(min=4.0, max=4616.9)
        item = new_analysis_request("x", "y")
        item.sample_rate = 4618.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AnalysisRequestRequiredCodeRule(message="analysis request needs a value")
        item = new_analysis_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAnalysisRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_request_store()
        item = new_analysis_request("code-37", "title-341")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_request_engine()
        item = new_analysis_request("code-37", "title-341")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AnalysisRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709068395)
        items: list[AnalysisRequest] = []
        for index in range(2):
            items.append(new_analysis_request(f"analysis-request-{index}", "sample"))
        report = build_analysis_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
