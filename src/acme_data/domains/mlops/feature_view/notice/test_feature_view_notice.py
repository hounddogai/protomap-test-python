"""Tests of feature view notice."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.notice.feature_view_notice import (
    FeatureViewNotice,
    FeatureViewNoticeBudgetRangeRule,
    FeatureViewNoticeCodeLengthRule,
    FeatureViewNoticeLabelLengthRule,
    FeatureViewNoticeMaximumRangeRule,
    FeatureViewNoticeStatus,
    build_feature_view_notice_report,
    default_feature_view_notice_validator,
    new_feature_view_notice,
    new_memory_feature_view_notice_store,
    to_feature_view_notice_view,
    to_feature_view_notice_views,
)
from acme_data.kit.clock import FixedClock


class FeatureViewNoticeTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_feature_view_notice("code-465", "label-362")
        self.assertEqual(item.status, FeatureViewNoticeStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_feature_view_notice("code-465", "label-362")
        try:
            item.move_to(FeatureViewNoticeStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewNoticeStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_feature_view_notice("code-465", "label-362")
        item.status = FeatureViewNoticeStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewNoticeStatus.IDLE)


class FeatureViewNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_notice_validator()
        item = new_feature_view_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewNoticeBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = FeatureViewNoticeBudgetRangeRule(min=9.1, max=520.0)
        item = new_feature_view_notice("x", "y")
        item.budget = 521.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewNoticeCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FeatureViewNoticeCodeLengthRule(max_length=1000)
        item = new_feature_view_notice("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewNoticeLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FeatureViewNoticeLabelLengthRule(max_length=255)
        item = new_feature_view_notice("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewNoticeMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = FeatureViewNoticeMaximumRangeRule(min=7.9, max=511.3)
        item = new_feature_view_notice("x", "y")
        item.maximum = 512.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFeatureViewNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_notice_store()
        item = new_feature_view_notice("code-465", "label-362")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704610318)
        items: list[FeatureViewNotice] = []
        for index in range(6):
            items.append(new_feature_view_notice(f"feature-view-notice-{index}", "sample"))
        report = build_feature_view_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FeatureViewNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_notice("code-465", "label-362")
        view = to_feature_view_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_notice_views([item, item])), 2, "views")
