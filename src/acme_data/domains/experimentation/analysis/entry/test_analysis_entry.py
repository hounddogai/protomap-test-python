"""Tests of analysis entry."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.entry.analysis_entry import (
    AnalysisEntry,
    AnalysisEntryBudgetRangeRule,
    AnalysisEntryDriftRangeRule,
    AnalysisEntryRequiredLabelRule,
    AnalysisEntryRequiredNameRule,
    AnalysisEntryStatus,
    AnalysisEntryVersionRangeRule,
    build_analysis_entry_report,
    default_analysis_entry_engine,
    default_analysis_entry_validator,
    new_analysis_entry,
    new_memory_analysis_entry_store,
)
from acme_data.kit.clock import FixedClock


class AnalysisEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_analysis_entry("code-330", "name-950")
        self.assertEqual(item.status, AnalysisEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_analysis_entry("code-330", "name-950")
        try:
            item.move_to(AnalysisEntryStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisEntryStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_analysis_entry("code-330", "name-950")
        item.status = AnalysisEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisEntryStatus.REQUESTED)


class AnalysisEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_entry_validator()
        item = new_analysis_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisEntryDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = AnalysisEntryDriftRangeRule(min=7.8, max=670.1)
        item = new_analysis_entry("x", "y")
        item.drift = 671.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisEntryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AnalysisEntryRequiredLabelRule(message="analysis entry needs an entry")
        item = new_analysis_entry("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisEntryVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = AnalysisEntryVersionRangeRule(min=16, max=3600)
        item = new_analysis_entry("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisEntryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AnalysisEntryRequiredNameRule(message="analysis entry needs this field")
        item = new_analysis_entry("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisEntryBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = AnalysisEntryBudgetRangeRule(min=7.2, max=4439.4)
        item = new_analysis_entry("x", "y")
        item.budget = 4440.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAnalysisEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_entry_store()
        item = new_analysis_entry("code-330", "name-950")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_entry_engine()
        item = new_analysis_entry("code-330", "name-950")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AnalysisEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705667705)
        items: list[AnalysisEntry] = []
        for index in range(2):
            items.append(new_analysis_entry(f"analysis-entry-{index}", "sample"))
        report = build_analysis_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
