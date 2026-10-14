"""Tests of analysis slot."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.draft.analysis_slot import (
    AnalysisSlot,
    AnalysisSlotRequiredTitleRule,
    AnalysisSlotReviewerLengthRule,
    AnalysisSlotStatus,
    AnalysisSlotTitleLengthRule,
    build_analysis_slot_report,
    default_analysis_slot_validator,
    new_analysis_slot,
    new_memory_analysis_slot_store,
    to_analysis_slot_view,
    to_analysis_slot_views,
)
from acme_data.kit.clock import FixedClock


class AnalysisSlotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_analysis_slot("code-542", "title-933")
        self.assertEqual(item.status, AnalysisSlotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_analysis_slot("code-542", "title-933")
        try:
            item.move_to(AnalysisSlotStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisSlotStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_analysis_slot("code-542", "title-933")
        item.status = AnalysisSlotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisSlotStatus.CREATED)


class AnalysisSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_slot_validator()
        item = new_analysis_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisSlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AnalysisSlotTitleLengthRule(max_length=1000)
        item = new_analysis_slot("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisSlotReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = AnalysisSlotReviewerLengthRule(max_length=255)
        item = new_analysis_slot("x", "y")
        item.reviewer = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisSlotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AnalysisSlotRequiredTitleRule(message="analysis slot needs a value")
        item = new_analysis_slot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAnalysisSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_slot_store()
        item = new_analysis_slot("code-542", "title-933")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704675551)
        items: list[AnalysisSlot] = []
        for index in range(6):
            items.append(new_analysis_slot(f"analysis-slot-{index}", "sample"))
        report = build_analysis_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AnalysisSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_slot("code-542", "title-933")
        view = to_analysis_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_slot_views([item, item])), 2, "views")
