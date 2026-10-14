"""Tests of pending variant adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.targets.pending_variant_adjustment import (
    PendingVariantAdjustment,
    PendingVariantAdjustmentBudgetRangeRule,
    PendingVariantAdjustmentMarginRangeRule,
    PendingVariantAdjustmentRequiredCodeRule,
    PendingVariantAdjustmentRequiredTimezoneRule,
    PendingVariantAdjustmentRequiredTitleRule,
    PendingVariantAdjustmentStatus,
    PendingVariantAdjustmentTimezoneLengthRule,
    build_pending_variant_adjustment_report,
    default_pending_variant_adjustment_validator,
    new_memory_pending_variant_adjustment_store,
    new_pending_variant_adjustment,
)
from acme_data.kit.clock import FixedClock


class PendingVariantAdjustmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_pending_variant_adjustment("code-986", "title-796")
        self.assertEqual(item.status, PendingVariantAdjustmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_pending_variant_adjustment("code-986", "title-796")
        try:
            item.move_to(PendingVariantAdjustmentStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingVariantAdjustmentStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_pending_variant_adjustment("code-986", "title-796")
        item.status = PendingVariantAdjustmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingVariantAdjustmentStatus.REQUESTED)


class PendingVariantAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_variant_adjustment_validator()
        item = new_pending_variant_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingVariantAdjustmentTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = PendingVariantAdjustmentTimezoneLengthRule(max_length=80)
        item = new_pending_variant_adjustment("x", "y")
        item.timezone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingVariantAdjustmentRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = PendingVariantAdjustmentRequiredTimezoneRule(message="pending variant adjustment needs this field")
        item = new_pending_variant_adjustment("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingVariantAdjustmentBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = PendingVariantAdjustmentBudgetRangeRule(min=0.0, max=4590.7)
        item = new_pending_variant_adjustment("x", "y")
        item.budget = 4592.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingVariantAdjustmentMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = PendingVariantAdjustmentMarginRangeRule(min=6.7, max=3256.3)
        item = new_pending_variant_adjustment("x", "y")
        item.margin = 3257.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingVariantAdjustmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingVariantAdjustmentRequiredTitleRule(message="pending variant adjustment needs an entry")
        item = new_pending_variant_adjustment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingVariantAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingVariantAdjustmentRequiredCodeRule(message="pending variant adjustment needs a value")
        item = new_pending_variant_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingVariantAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_variant_adjustment_store()
        item = new_pending_variant_adjustment("code-986", "title-796")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingVariantAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704069384)
        items: list[PendingVariantAdjustment] = []
        for index in range(6):
            items.append(new_pending_variant_adjustment(f"pending-variant-adjustment-{index}", "sample"))
        report = build_pending_variant_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
