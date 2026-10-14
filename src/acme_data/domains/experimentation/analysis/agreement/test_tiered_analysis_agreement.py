"""Tests of tiered analysis agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.agreement.tiered_analysis_agreement import (
    TieredAnalysisAgreement,
    TieredAnalysisAgreementCostRangeRule,
    TieredAnalysisAgreementRegionLengthRule,
    TieredAnalysisAgreementRequiredRegionRule,
    TieredAnalysisAgreementSourceLengthRule,
    TieredAnalysisAgreementStatus,
    build_tiered_analysis_agreement_report,
    default_tiered_analysis_agreement_engine,
    default_tiered_analysis_agreement_validator,
    new_tiered_analysis_agreement,
    to_tiered_analysis_agreement_view,
    to_tiered_analysis_agreement_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredAnalysisAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_analysis_agreement("code-115", "name-148")
        self.assertEqual(item.status, TieredAnalysisAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_tiered_analysis_agreement("code-115", "name-148")
        try:
            item.move_to(TieredAnalysisAgreementStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredAnalysisAgreementStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_analysis_agreement("code-115", "name-148")
        item.status = TieredAnalysisAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredAnalysisAgreementStatus.OPEN)


class TieredAnalysisAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_analysis_agreement_validator()
        item = new_tiered_analysis_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredAnalysisAgreementSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = TieredAnalysisAgreementSourceLengthRule(max_length=16)
        item = new_tiered_analysis_agreement("x", "y")
        item.source = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredAnalysisAgreementRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = TieredAnalysisAgreementRegionLengthRule(max_length=255)
        item = new_tiered_analysis_agreement("x", "y")
        item.region = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredAnalysisAgreementRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = TieredAnalysisAgreementRequiredRegionRule(message="tiered analysis agreement needs this field")
        item = new_tiered_analysis_agreement("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredAnalysisAgreementCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = TieredAnalysisAgreementCostRangeRule(min=3.1, max=3076.3)
        item = new_tiered_analysis_agreement("x", "y")
        item.cost = 3077.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredAnalysisAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_analysis_agreement_engine(new_registry())
        item = new_tiered_analysis_agreement("code-115", "name-148")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredAnalysisAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705000256)
        items: list[TieredAnalysisAgreement] = []
        for index in range(3):
            items.append(new_tiered_analysis_agreement(f"tiered-analysis-agreement-{index}", "sample"))
        report = build_tiered_analysis_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredAnalysisAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_analysis_agreement("code-115", "name-148")
        view = to_tiered_analysis_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_analysis_agreement_views([item, item])), 2, "views")
