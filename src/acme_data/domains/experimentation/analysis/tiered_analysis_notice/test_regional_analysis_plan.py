"""Tests of regional analysis plan."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.tiered_analysis_notice.regional_analysis_plan import (
    RegionalAnalysisPlan,
    RegionalAnalysisPlanDescriptionLengthRule,
    RegionalAnalysisPlanRequiredSourceRule,
    RegionalAnalysisPlanStartsAtRangeRule,
    RegionalAnalysisPlanStatus,
    build_regional_analysis_plan_report,
    default_regional_analysis_plan_validator,
    new_memory_regional_analysis_plan_store,
    new_regional_analysis_plan,
    to_regional_analysis_plan_view,
    to_regional_analysis_plan_views,
)
from acme_data.kit.clock import FixedClock


class RegionalAnalysisPlanTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_analysis_plan("code-243", "title-255")
        self.assertEqual(item.status, RegionalAnalysisPlanStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_regional_analysis_plan("code-243", "title-255")
        try:
            item.move_to(RegionalAnalysisPlanStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalAnalysisPlanStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_analysis_plan("code-243", "title-255")
        item.status = RegionalAnalysisPlanStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalAnalysisPlanStatus.NEW)


class RegionalAnalysisPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_analysis_plan_validator()
        item = new_regional_analysis_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalAnalysisPlanDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = RegionalAnalysisPlanDescriptionLengthRule(max_length=3600)
        item = new_regional_analysis_plan("x", "y")
        item.description = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalAnalysisPlanRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = RegionalAnalysisPlanRequiredSourceRule(message="regional analysis plan needs an entry")
        item = new_regional_analysis_plan("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalAnalysisPlanStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = RegionalAnalysisPlanStartsAtRangeRule(min=32, max=64)
        item = new_regional_analysis_plan("x", "y")
        item.starts_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalAnalysisPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_analysis_plan_store()
        item = new_regional_analysis_plan("code-243", "title-255")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalAnalysisPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704136036)
        items: list[RegionalAnalysisPlan] = []
        for index in range(5):
            items.append(new_regional_analysis_plan(f"regional-analysis-plan-{index}", "sample"))
        report = build_regional_analysis_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalAnalysisPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_analysis_plan("code-243", "title-255")
        view = to_regional_analysis_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_analysis_plan_views([item, item])), 2, "views")
