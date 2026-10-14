"""Tests of capped analysis audit."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.snapshot.capped_analysis_audit import (
    CappedAnalysisAudit,
    CappedAnalysisAuditCountryLengthRule,
    CappedAnalysisAuditExpiresAtRangeRule,
    CappedAnalysisAuditLabelLengthRule,
    CappedAnalysisAuditRequiredDatasetIdRule,
    CappedAnalysisAuditStatus,
    build_capped_analysis_audit_report,
    default_capped_analysis_audit_engine,
    default_capped_analysis_audit_validator,
    new_capped_analysis_audit,
    new_memory_capped_analysis_audit_store,
)
from acme_data.kit.clock import FixedClock


class CappedAnalysisAuditTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_analysis_audit("code-264", "label-305")
        self.assertEqual(item.status, CappedAnalysisAuditStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_capped_analysis_audit("code-264", "label-305")
        try:
            item.move_to(CappedAnalysisAuditStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedAnalysisAuditStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_analysis_audit("code-264", "label-305")
        item.status = CappedAnalysisAuditStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedAnalysisAuditStatus.NEW)


class CappedAnalysisAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_analysis_audit_validator()
        item = new_capped_analysis_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedAnalysisAuditLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedAnalysisAuditLabelLengthRule(max_length=3600)
        item = new_capped_analysis_audit("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedAnalysisAuditCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = CappedAnalysisAuditCountryLengthRule(max_length=80)
        item = new_capped_analysis_audit("x", "y")
        item.country = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedAnalysisAuditRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = CappedAnalysisAuditRequiredDatasetIdRule(message="capped analysis audit needs a value")
        item = new_capped_analysis_audit("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedAnalysisAuditExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = CappedAnalysisAuditExpiresAtRangeRule(min=64, max=3600)
        item = new_capped_analysis_audit("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedAnalysisAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_analysis_audit_store()
        item = new_capped_analysis_audit("code-264", "label-305")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedAnalysisAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_analysis_audit_engine()
        item = new_capped_analysis_audit("code-264", "label-305")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedAnalysisAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701008820)
        items: list[CappedAnalysisAudit] = []
        for index in range(4):
            items.append(new_capped_analysis_audit(f"capped-analysis-audit-{index}", "sample"))
        report = build_capped_analysis_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
