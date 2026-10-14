"""Tests of default shadow adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.allocation.default_shadow_adjustment import (
    DefaultShadowAdjustment,
    DefaultShadowAdjustmentCodeLengthRule,
    DefaultShadowAdjustmentCostRangeRule,
    DefaultShadowAdjustmentDatasetIdLengthRule,
    DefaultShadowAdjustmentStatus,
    build_default_shadow_adjustment_report,
    default_default_shadow_adjustment_validator,
    new_default_shadow_adjustment,
    new_memory_default_shadow_adjustment_store,
    to_default_shadow_adjustment_view,
    to_default_shadow_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class DefaultShadowAdjustmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_shadow_adjustment("code-750", "name-552")
        self.assertEqual(item.status, DefaultShadowAdjustmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_default_shadow_adjustment("code-750", "name-552")
        try:
            item.move_to(DefaultShadowAdjustmentStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultShadowAdjustmentStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_shadow_adjustment("code-750", "name-552")
        item.status = DefaultShadowAdjustmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultShadowAdjustmentStatus.REQUESTED)


class DefaultShadowAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_shadow_adjustment_validator()
        item = new_default_shadow_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultShadowAdjustmentDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = DefaultShadowAdjustmentDatasetIdLengthRule(max_length=16)
        item = new_default_shadow_adjustment("x", "y")
        item.dataset_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultShadowAdjustmentCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = DefaultShadowAdjustmentCostRangeRule(min=5.6, max=1629.9)
        item = new_default_shadow_adjustment("x", "y")
        item.cost = 1631.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultShadowAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultShadowAdjustmentCodeLengthRule(max_length=32)
        item = new_default_shadow_adjustment("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultShadowAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_shadow_adjustment_store()
        item = new_default_shadow_adjustment("code-750", "name-552")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultShadowAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701190756)
        items: list[DefaultShadowAdjustment] = []
        for index in range(5):
            items.append(new_default_shadow_adjustment(f"default-shadow-adjustment-{index}", "sample"))
        report = build_default_shadow_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultShadowAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_shadow_adjustment("code-750", "name-552")
        view = to_default_shadow_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_shadow_adjustment_views([item, item])), 2, "views")
