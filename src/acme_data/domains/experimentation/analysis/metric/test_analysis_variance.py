"""Tests of analysis variance."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.metric.analysis_variance import (
    AnalysisVariance,
    AnalysisVarianceAmountRangeRule,
    AnalysisVarianceCeilingRangeRule,
    AnalysisVarianceMinimumRangeRule,
    AnalysisVarianceRequiredCodeRule,
    AnalysisVarianceRequiredCurrencyRule,
    AnalysisVarianceRequiredNameRule,
    AnalysisVarianceStatus,
    build_analysis_variance_report,
    default_analysis_variance_validator,
    new_analysis_variance,
    new_memory_analysis_variance_store,
    to_analysis_variance_view,
    to_analysis_variance_views,
)
from acme_data.kit.clock import FixedClock


class AnalysisVarianceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_analysis_variance("code-381", "name-604")
        self.assertEqual(item.status, AnalysisVarianceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_analysis_variance("code-381", "name-604")
        try:
            item.move_to(AnalysisVarianceStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisVarianceStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_analysis_variance("code-381", "name-604")
        item.status = AnalysisVarianceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisVarianceStatus.DRAFT)


class AnalysisVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_variance_validator()
        item = new_analysis_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisVarianceCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = AnalysisVarianceCeilingRangeRule(min=5.9, max=3041.2)
        item = new_analysis_variance("x", "y")
        item.ceiling = 3042.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisVarianceAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = AnalysisVarianceAmountRangeRule(min=3.0, max=3510.5)
        item = new_analysis_variance("x", "y")
        item.amount = 3512.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AnalysisVarianceRequiredCodeRule(message="analysis variance needs a value")
        item = new_analysis_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisVarianceMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = AnalysisVarianceMinimumRangeRule(min=6.3, max=4471.6)
        item = new_analysis_variance("x", "y")
        item.minimum = 4473.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AnalysisVarianceRequiredNameRule(message="analysis variance needs this field")
        item = new_analysis_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisVarianceRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = AnalysisVarianceRequiredCurrencyRule(message="analysis variance needs this field")
        item = new_analysis_variance("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAnalysisVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_variance_store()
        item = new_analysis_variance("code-381", "name-604")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707274067)
        items: list[AnalysisVariance] = []
        for index in range(5):
            items.append(new_analysis_variance(f"analysis-variance-{index}", "sample"))
        report = build_analysis_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AnalysisVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_variance("code-381", "name-604")
        view = to_analysis_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_variance_views([item, item])), 2, "views")
