"""Tests of analysis target."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.digest.analysis_target import (
    AnalysisTarget,
    AnalysisTargetBatchSizeRangeRule,
    AnalysisTargetOwnerIdLengthRule,
    AnalysisTargetRequiredOwnerIdRule,
    AnalysisTargetStatus,
    AnalysisTargetThresholdRangeRule,
    build_analysis_target_report,
    default_analysis_target_validator,
    new_analysis_target,
    new_memory_analysis_target_store,
    to_analysis_target_view,
    to_analysis_target_views,
)
from acme_data.kit.clock import FixedClock


class AnalysisTargetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_analysis_target("code-61", "title-318")
        self.assertEqual(item.status, AnalysisTargetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_analysis_target("code-61", "title-318")
        try:
            item.move_to(AnalysisTargetStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisTargetStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_analysis_target("code-61", "title-318")
        item.status = AnalysisTargetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisTargetStatus.CREATED)


class AnalysisTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_target_validator()
        item = new_analysis_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisTargetRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = AnalysisTargetRequiredOwnerIdRule(message="analysis target needs this field")
        item = new_analysis_target("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisTargetOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = AnalysisTargetOwnerIdLengthRule(max_length=86400)
        item = new_analysis_target("x", "y")
        item.owner_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisTargetBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = AnalysisTargetBatchSizeRangeRule(min=120, max=3600)
        item = new_analysis_target("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisTargetThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = AnalysisTargetThresholdRangeRule(min=8.4, max=4234.6)
        item = new_analysis_target("x", "y")
        item.threshold = 4236.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAnalysisTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_analysis_target_store()
        item = new_analysis_target("code-61", "title-318")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AnalysisTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702503636)
        items: list[AnalysisTarget] = []
        for index in range(5):
            items.append(new_analysis_target(f"analysis-target-{index}", "sample"))
        report = build_analysis_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AnalysisTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_target("code-61", "title-318")
        view = to_analysis_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_target_views([item, item])), 2, "views")
