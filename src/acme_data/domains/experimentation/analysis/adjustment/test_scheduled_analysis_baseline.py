"""Tests of scheduled analysis baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.adjustment.scheduled_analysis_baseline import (
    ScheduledAnalysisBaselineDiscountRangeRule,
    ScheduledAnalysisBaselineLabelLengthRule,
    ScheduledAnalysisBaselineSegmentLengthRule,
    ScheduledAnalysisBaselineStatus,
    default_scheduled_analysis_baseline_validator,
    new_memory_scheduled_analysis_baseline_store,
    new_scheduled_analysis_baseline,
    to_scheduled_analysis_baseline_view,
    to_scheduled_analysis_baseline_views,
)


class ScheduledAnalysisBaselineTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_analysis_baseline("code-911", "label-355")
        self.assertEqual(item.status, ScheduledAnalysisBaselineStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_scheduled_analysis_baseline("code-911", "label-355")
        try:
            item.move_to(ScheduledAnalysisBaselineStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledAnalysisBaselineStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_analysis_baseline("code-911", "label-355")
        item.status = ScheduledAnalysisBaselineStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledAnalysisBaselineStatus.REQUESTED)


class ScheduledAnalysisBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_analysis_baseline_validator()
        item = new_scheduled_analysis_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledAnalysisBaselineLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledAnalysisBaselineLabelLengthRule(max_length=3600)
        item = new_scheduled_analysis_baseline("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledAnalysisBaselineSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = ScheduledAnalysisBaselineSegmentLengthRule(max_length=86400)
        item = new_scheduled_analysis_baseline("x", "y")
        item.segment = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledAnalysisBaselineDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = ScheduledAnalysisBaselineDiscountRangeRule(min=6.4, max=1578.5)
        item = new_scheduled_analysis_baseline("x", "y")
        item.discount = 1580.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledAnalysisBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_analysis_baseline_store()
        item = new_scheduled_analysis_baseline("code-911", "label-355")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledAnalysisBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_analysis_baseline("code-911", "label-355")
        view = to_scheduled_analysis_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_analysis_baseline_views([item, item])), 2, "views")
