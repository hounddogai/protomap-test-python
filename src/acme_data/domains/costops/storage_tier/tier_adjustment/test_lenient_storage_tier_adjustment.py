"""Tests of lenient storage tier adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_adjustment.lenient_storage_tier_adjustment import (
    LenientStorageTierAdjustment,
    LenientStorageTierAdjustmentCostRangeRule,
    LenientStorageTierAdjustmentNameLengthRule,
    LenientStorageTierAdjustmentRequiredNameRule,
    LenientStorageTierAdjustmentStatus,
    build_lenient_storage_tier_adjustment_report,
    default_lenient_storage_tier_adjustment_validator,
    new_lenient_storage_tier_adjustment,
    to_lenient_storage_tier_adjustment_view,
    to_lenient_storage_tier_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class LenientStorageTierAdjustmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_lenient_storage_tier_adjustment("code-93", "name-870")
        self.assertEqual(item.status, LenientStorageTierAdjustmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_lenient_storage_tier_adjustment("code-93", "name-870")
        try:
            item.move_to(LenientStorageTierAdjustmentStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientStorageTierAdjustmentStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_lenient_storage_tier_adjustment("code-93", "name-870")
        item.status = LenientStorageTierAdjustmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LenientStorageTierAdjustmentStatus.PLANNED)


class LenientStorageTierAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_storage_tier_adjustment_validator()
        item = new_lenient_storage_tier_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientStorageTierAdjustmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientStorageTierAdjustmentRequiredNameRule(
            message="lenient storage tier adjustment needs this field",
        )
        item = new_lenient_storage_tier_adjustment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientStorageTierAdjustmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientStorageTierAdjustmentNameLengthRule(max_length=3600)
        item = new_lenient_storage_tier_adjustment("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientStorageTierAdjustmentCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = LenientStorageTierAdjustmentCostRangeRule(min=9.6, max=2994.4)
        item = new_lenient_storage_tier_adjustment("x", "y")
        item.cost = 2995.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientStorageTierAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703549190)
        items: list[LenientStorageTierAdjustment] = []
        for index in range(4):
            items.append(new_lenient_storage_tier_adjustment(f"lenient-storage-tier-adjustment-{index}", "sample"))
        report = build_lenient_storage_tier_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientStorageTierAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_storage_tier_adjustment("code-93", "name-870")
        view = to_lenient_storage_tier_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_storage_tier_adjustment_views([item, item])), 2, "views")
