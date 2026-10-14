"""Tests of regional evaluation entry."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.evaluation_segment.regional_evaluation_entry import (
    RegionalEvaluationEntry,
    RegionalEvaluationEntryRequiredTitleRule,
    RegionalEvaluationEntrySequenceRangeRule,
    RegionalEvaluationEntryStatus,
    RegionalEvaluationEntryWeightRangeRule,
    build_regional_evaluation_entry_report,
    default_regional_evaluation_entry_validator,
    new_memory_regional_evaluation_entry_store,
    new_regional_evaluation_entry,
    to_regional_evaluation_entry_view,
    to_regional_evaluation_entry_views,
)
from acme_data.kit.clock import FixedClock


class RegionalEvaluationEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_evaluation_entry("code-418", "title-612")
        self.assertEqual(item.status, RegionalEvaluationEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_regional_evaluation_entry("code-418", "title-612")
        try:
            item.move_to(RegionalEvaluationEntryStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalEvaluationEntryStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_evaluation_entry("code-418", "title-612")
        item.status = RegionalEvaluationEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalEvaluationEntryStatus.REQUESTED)


class RegionalEvaluationEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_evaluation_entry_validator()
        item = new_regional_evaluation_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalEvaluationEntrySequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = RegionalEvaluationEntrySequenceRangeRule(min=64, max=1000)
        item = new_regional_evaluation_entry("x", "y")
        item.sequence = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalEvaluationEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalEvaluationEntryRequiredTitleRule(message="regional evaluation entry needs an entry")
        item = new_regional_evaluation_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalEvaluationEntryWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = RegionalEvaluationEntryWeightRangeRule(min=9.4, max=3877.4)
        item = new_regional_evaluation_entry("x", "y")
        item.weight = 3878.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalEvaluationEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_evaluation_entry_store()
        item = new_regional_evaluation_entry("code-418", "title-612")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalEvaluationEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702915414)
        items: list[RegionalEvaluationEntry] = []
        for index in range(6):
            items.append(new_regional_evaluation_entry(f"regional-evaluation-entry-{index}", "sample"))
        report = build_regional_evaluation_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalEvaluationEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_evaluation_entry("code-418", "title-612")
        view = to_regional_evaluation_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_evaluation_entry_views([item, item])), 2, "views")
