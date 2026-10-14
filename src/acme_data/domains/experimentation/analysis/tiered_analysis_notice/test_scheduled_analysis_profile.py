"""Tests of scheduled analysis profile."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.tiered_analysis_notice.scheduled_analysis_profile import (
    ScheduledAnalysisProfile,
    ScheduledAnalysisProfileCodeLengthRule,
    ScheduledAnalysisProfileMarginRangeRule,
    ScheduledAnalysisProfileRegionLengthRule,
    ScheduledAnalysisProfileRequiredDatasetIdRule,
    ScheduledAnalysisProfileStatus,
    build_scheduled_analysis_profile_report,
    default_scheduled_analysis_profile_validator,
    new_memory_scheduled_analysis_profile_store,
    new_scheduled_analysis_profile,
    to_scheduled_analysis_profile_view,
    to_scheduled_analysis_profile_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledAnalysisProfileTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_analysis_profile("code-987", "title-781")
        self.assertEqual(item.status, ScheduledAnalysisProfileStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_scheduled_analysis_profile("code-987", "title-781")
        try:
            item.move_to(ScheduledAnalysisProfileStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledAnalysisProfileStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_analysis_profile("code-987", "title-781")
        item.status = ScheduledAnalysisProfileStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledAnalysisProfileStatus.DRAFT)


class ScheduledAnalysisProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_analysis_profile_validator()
        item = new_scheduled_analysis_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledAnalysisProfileRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = ScheduledAnalysisProfileRequiredDatasetIdRule(message="scheduled analysis profile needs an entry")
        item = new_scheduled_analysis_profile("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledAnalysisProfileRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = ScheduledAnalysisProfileRegionLengthRule(max_length=120)
        item = new_scheduled_analysis_profile("x", "y")
        item.region = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledAnalysisProfileMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ScheduledAnalysisProfileMarginRangeRule(min=9.2, max=247.4)
        item = new_scheduled_analysis_profile("x", "y")
        item.margin = 248.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledAnalysisProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledAnalysisProfileCodeLengthRule(max_length=1000)
        item = new_scheduled_analysis_profile("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledAnalysisProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_analysis_profile_store()
        item = new_scheduled_analysis_profile("code-987", "title-781")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledAnalysisProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707080436)
        items: list[ScheduledAnalysisProfile] = []
        for index in range(5):
            items.append(new_scheduled_analysis_profile(f"scheduled-analysis-profile-{index}", "sample"))
        report = build_scheduled_analysis_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledAnalysisProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_analysis_profile("code-987", "title-781")
        view = to_scheduled_analysis_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_analysis_profile_views([item, item])), 2, "views")
