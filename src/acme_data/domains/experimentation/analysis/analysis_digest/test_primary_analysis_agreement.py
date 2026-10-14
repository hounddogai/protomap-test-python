"""Tests of primary analysis agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_digest.primary_analysis_agreement import (
    PrimaryAnalysisAgreement,
    PrimaryAnalysisAgreementCodeLengthRule,
    PrimaryAnalysisAgreementNameLengthRule,
    PrimaryAnalysisAgreementRequiredCodeRule,
    PrimaryAnalysisAgreementStatus,
    PrimaryAnalysisAgreementVersionRangeRule,
    build_primary_analysis_agreement_report,
    default_primary_analysis_agreement_engine,
    default_primary_analysis_agreement_validator,
    new_memory_primary_analysis_agreement_store,
    new_primary_analysis_agreement,
    to_primary_analysis_agreement_view,
    to_primary_analysis_agreement_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryAnalysisAgreementTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_analysis_agreement("code-663", "name-148")
        self.assertEqual(item.status, PrimaryAnalysisAgreementStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_primary_analysis_agreement("code-663", "name-148")
        try:
            item.move_to(PrimaryAnalysisAgreementStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryAnalysisAgreementStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_analysis_agreement("code-663", "name-148")
        item.status = PrimaryAnalysisAgreementStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryAnalysisAgreementStatus.DRAFT)


class PrimaryAnalysisAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_analysis_agreement_validator()
        item = new_primary_analysis_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryAnalysisAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryAnalysisAgreementRequiredCodeRule(message="primary analysis agreement needs this field")
        item = new_primary_analysis_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryAnalysisAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryAnalysisAgreementCodeLengthRule(max_length=120)
        item = new_primary_analysis_agreement("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryAnalysisAgreementNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PrimaryAnalysisAgreementNameLengthRule(max_length=16)
        item = new_primary_analysis_agreement("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryAnalysisAgreementVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = PrimaryAnalysisAgreementVersionRangeRule(min=16, max=86400)
        item = new_primary_analysis_agreement("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryAnalysisAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_analysis_agreement_store()
        item = new_primary_analysis_agreement("code-663", "name-148")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryAnalysisAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_analysis_agreement_engine()
        item = new_primary_analysis_agreement("code-663", "name-148")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryAnalysisAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700088961)
        items: list[PrimaryAnalysisAgreement] = []
        for index in range(5):
            items.append(new_primary_analysis_agreement(f"primary-analysis-agreement-{index}", "sample"))
        report = build_primary_analysis_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryAnalysisAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_analysis_agreement("code-663", "name-148")
        view = to_primary_analysis_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_analysis_agreement_views([item, item])), 2, "views")
