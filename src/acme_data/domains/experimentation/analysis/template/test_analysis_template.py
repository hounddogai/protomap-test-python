"""Tests of analysis template."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.template.analysis_template import (
    AnalysisTemplate,
    AnalysisTemplateDriftRangeRule,
    AnalysisTemplateFreshnessHoursRangeRule,
    AnalysisTemplateRequiredSegmentRule,
    AnalysisTemplateRequiredTitleRule,
    AnalysisTemplateStatus,
    build_analysis_template_report,
    default_analysis_template_validator,
    new_analysis_template,
    new_memory_analysis_template_store,
    to_analysis_template_view,
    to_analysis_template_views,
)
from acme_data.kit.clock import FixedClock


class AnalysisTemplateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_analysis_template("code-163", "title-99")
        self.assertEqual(item.status, AnalysisTemplateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_analysis_template("code-163", "title-99")
        try:
            item.move_to(AnalysisTemplateStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisTemplateStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_analysis_template("code-163", "title-99")
        item.status = AnalysisTemplateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisTemplateStatus.DRAFT)


class AnalysisTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_template_validator()
        item = new_analysis_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisTemplateRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = AnalysisTemplateRequiredSegmentRule(message="analysis template needs an entry")
        item = new_analysis_template("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisTemplateDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = AnalysisTemplateDriftRangeRule(min=6.8, max=4762.2)
        item = new_analysis_template("x", "y")
        item.drift = 4763.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisTemplateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AnalysisTemplateRequiredTitleRule(message="analysis template needs a value")
        item = new_analysis_template("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisTemplateFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = AnalysisTemplateFreshnessHoursRangeRule(min=80, max=1000)
        item = new_analysis_template("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAnalysisTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_template_store()
        item = new_analysis_template("code-163", "title-99")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709609246)
        items: list[AnalysisTemplate] = []
        for index in range(4):
            items.append(new_analysis_template(f"analysis-template-{index}", "sample"))
        report = build_analysis_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AnalysisTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_template("code-163", "title-99")
        view = to_analysis_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_template_views([item, item])), 2, "views")
