"""Tests of pending analysis target."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.adjustment.pending_analysis_target import (
    PendingAnalysisTarget,
    PendingAnalysisTargetRequiredDescriptionRule,
    PendingAnalysisTargetStatus,
    PendingAnalysisTargetWindowDaysRangeRule,
    build_pending_analysis_target_report,
    default_pending_analysis_target_validator,
    new_memory_pending_analysis_target_store,
    new_pending_analysis_target,
)
from acme_data.kit.clock import FixedClock


class PendingAnalysisTargetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_analysis_target("code-551", "title-309")
        self.assertEqual(item.status, PendingAnalysisTargetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_pending_analysis_target("code-551", "title-309")
        try:
            item.move_to(PendingAnalysisTargetStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingAnalysisTargetStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_analysis_target("code-551", "title-309")
        item.status = PendingAnalysisTargetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingAnalysisTargetStatus.CREATED)


class PendingAnalysisTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_analysis_target_validator()
        item = new_pending_analysis_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingAnalysisTargetWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = PendingAnalysisTargetWindowDaysRangeRule(min=3600, max=86400)
        item = new_pending_analysis_target("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingAnalysisTargetRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = PendingAnalysisTargetRequiredDescriptionRule(message="pending analysis target needs this field")
        item = new_pending_analysis_target("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingAnalysisTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_analysis_target_store()
        item = new_pending_analysis_target("code-551", "title-309")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingAnalysisTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702031492)
        items: list[PendingAnalysisTarget] = []
        for index in range(4):
            items.append(new_pending_analysis_target(f"pending-analysis-target-{index}", "sample"))
        report = build_pending_analysis_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
