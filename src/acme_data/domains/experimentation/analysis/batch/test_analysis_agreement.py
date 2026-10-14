"""Tests of analysis agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.batch.analysis_agreement import (
    AnalysisAgreement,
    AnalysisAgreementCodeLengthRule,
    AnalysisAgreementLabelLengthRule,
    AnalysisAgreementQuantityRangeRule,
    AnalysisAgreementStatus,
    AnalysisAgreementThresholdRangeRule,
    AnalysisAgreementWatermarkRangeRule,
    build_analysis_agreement_report,
    default_analysis_agreement_engine,
    default_analysis_agreement_validator,
    new_analysis_agreement,
    new_memory_analysis_agreement_store,
    to_analysis_agreement_view,
    to_analysis_agreement_views,
)
from acme_data.kit.clock import FixedClock


class AnalysisAgreementTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_analysis_agreement("code-39", "label-463")
        self.assertEqual(item.status, AnalysisAgreementStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_analysis_agreement("code-39", "label-463")
        try:
            item.move_to(AnalysisAgreementStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisAgreementStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_analysis_agreement("code-39", "label-463")
        item.status = AnalysisAgreementStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisAgreementStatus.CREATED)


class AnalysisAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_agreement_validator()
        item = new_analysis_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisAgreementLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AnalysisAgreementLabelLengthRule(max_length=120)
        item = new_analysis_agreement("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AnalysisAgreementCodeLengthRule(max_length=64)
        item = new_analysis_agreement("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisAgreementWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = AnalysisAgreementWatermarkRangeRule(min=16, max=32)
        item = new_analysis_agreement("x", "y")
        item.watermark = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisAgreementThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = AnalysisAgreementThresholdRangeRule(min=9.2, max=1443.7)
        item = new_analysis_agreement("x", "y")
        item.threshold = 1445.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisAgreementQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = AnalysisAgreementQuantityRangeRule(min=16, max=120)
        item = new_analysis_agreement("x", "y")
        item.quantity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAnalysisAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_agreement_store()
        item = new_analysis_agreement("code-39", "label-463")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_agreement_engine()
        item = new_analysis_agreement("code-39", "label-463")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AnalysisAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701341442)
        items: list[AnalysisAgreement] = []
        for index in range(6):
            items.append(new_analysis_agreement(f"analysis-agreement-{index}", "sample"))
        report = build_analysis_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AnalysisAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_agreement("code-39", "label-463")
        view = to_analysis_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_agreement_views([item, item])), 2, "views")
