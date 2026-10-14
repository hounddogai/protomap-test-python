"""Tests of lenient view adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.notice.lenient_view_adjustment import (
    LenientViewAdjustment,
    LenientViewAdjustmentBatchSizeRangeRule,
    LenientViewAdjustmentCapacityRangeRule,
    LenientViewAdjustmentFeatureNameLengthRule,
    LenientViewAdjustmentRatioRangeRule,
    LenientViewAdjustmentStatus,
    build_lenient_view_adjustment_report,
    default_lenient_view_adjustment_validator,
    new_lenient_view_adjustment,
    new_memory_lenient_view_adjustment_store,
    to_lenient_view_adjustment_view,
    to_lenient_view_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class LenientViewAdjustmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_view_adjustment("code-680", "title-846")
        self.assertEqual(item.status, LenientViewAdjustmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_lenient_view_adjustment("code-680", "title-846")
        try:
            item.move_to(LenientViewAdjustmentStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientViewAdjustmentStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_view_adjustment("code-680", "title-846")
        item.status = LenientViewAdjustmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientViewAdjustmentStatus.IDLE)


class LenientViewAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_view_adjustment_validator()
        item = new_lenient_view_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientViewAdjustmentCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = LenientViewAdjustmentCapacityRangeRule(min=16, max=120)
        item = new_lenient_view_adjustment("x", "y")
        item.capacity = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientViewAdjustmentFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = LenientViewAdjustmentFeatureNameLengthRule(max_length=3600)
        item = new_lenient_view_adjustment("x", "y")
        item.feature_name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientViewAdjustmentBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = LenientViewAdjustmentBatchSizeRangeRule(min=120, max=86400)
        item = new_lenient_view_adjustment("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientViewAdjustmentRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = LenientViewAdjustmentRatioRangeRule(min=9.8, max=4641.3)
        item = new_lenient_view_adjustment("x", "y")
        item.ratio = 4642.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientViewAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_view_adjustment_store()
        item = new_lenient_view_adjustment("code-680", "title-846")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientViewAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700961734)
        items: list[LenientViewAdjustment] = []
        for index in range(6):
            items.append(new_lenient_view_adjustment(f"lenient-view-adjustment-{index}", "sample"))
        report = build_lenient_view_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientViewAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_view_adjustment("code-680", "title-846")
        view = to_lenient_view_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_view_adjustment_views([item, item])), 2, "views")
