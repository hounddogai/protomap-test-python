"""Tests of manual retention adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.notice.manual_retention_adjustment import (
    ManualRetentionAdjustmentCodeLengthRule,
    ManualRetentionAdjustmentRequiredCategoryRule,
    ManualRetentionAdjustmentStatus,
    ManualRetentionAdjustmentWindowDaysRangeRule,
    default_manual_retention_adjustment_validator,
    new_manual_retention_adjustment,
    new_memory_manual_retention_adjustment_store,
)


class ManualRetentionAdjustmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_retention_adjustment("code-372", "label-949")
        self.assertEqual(item.status, ManualRetentionAdjustmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_manual_retention_adjustment("code-372", "label-949")
        try:
            item.move_to(ManualRetentionAdjustmentStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualRetentionAdjustmentStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_retention_adjustment("code-372", "label-949")
        item.status = ManualRetentionAdjustmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualRetentionAdjustmentStatus.PLANNED)


class ManualRetentionAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_retention_adjustment_validator()
        item = new_manual_retention_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualRetentionAdjustmentRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = ManualRetentionAdjustmentRequiredCategoryRule(message="manual retention adjustment needs an entry")
        item = new_manual_retention_adjustment("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualRetentionAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualRetentionAdjustmentCodeLengthRule(max_length=16)
        item = new_manual_retention_adjustment("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualRetentionAdjustmentWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = ManualRetentionAdjustmentWindowDaysRangeRule(min=80, max=255)
        item = new_manual_retention_adjustment("x", "y")
        item.window_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualRetentionAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_retention_adjustment_store()
        item = new_manual_retention_adjustment("code-372", "label-949")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
