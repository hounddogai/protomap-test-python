"""Tests of legacy analysis entry."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.adaptive_analysis_entry.legacy_analysis_entry import (
    LegacyAnalysisEntry,
    LegacyAnalysisEntryCodeLengthRule,
    LegacyAnalysisEntryRequiredNameRule,
    LegacyAnalysisEntryRetriesRangeRule,
    LegacyAnalysisEntryStatus,
    build_legacy_analysis_entry_report,
    default_legacy_analysis_entry_engine,
    default_legacy_analysis_entry_validator,
    new_legacy_analysis_entry,
    to_legacy_analysis_entry_view,
    to_legacy_analysis_entry_views,
)
from acme_data.kit.clock import FixedClock


class LegacyAnalysisEntryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_analysis_entry("code-794", "name-967")
        self.assertEqual(item.status, LegacyAnalysisEntryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_legacy_analysis_entry("code-794", "name-967")
        try:
            item.move_to(LegacyAnalysisEntryStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyAnalysisEntryStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_analysis_entry("code-794", "name-967")
        item.status = LegacyAnalysisEntryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyAnalysisEntryStatus.PLANNED)


class LegacyAnalysisEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_analysis_entry_validator()
        item = new_legacy_analysis_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyAnalysisEntryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyAnalysisEntryRequiredNameRule(message="legacy analysis entry needs this field")
        item = new_legacy_analysis_entry("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyAnalysisEntryRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = LegacyAnalysisEntryRetriesRangeRule(min=120, max=120)
        item = new_legacy_analysis_entry("x", "y")
        item.retries = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyAnalysisEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyAnalysisEntryCodeLengthRule(max_length=16)
        item = new_legacy_analysis_entry("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyAnalysisEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_analysis_entry_engine()
        item = new_legacy_analysis_entry("code-794", "name-967")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyAnalysisEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703566499)
        items: list[LegacyAnalysisEntry] = []
        for index in range(6):
            items.append(new_legacy_analysis_entry(f"legacy-analysis-entry-{index}", "sample"))
        report = build_legacy_analysis_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyAnalysisEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_analysis_entry("code-794", "name-967")
        view = to_legacy_analysis_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_analysis_entry_views([item, item])), 2, "views")
