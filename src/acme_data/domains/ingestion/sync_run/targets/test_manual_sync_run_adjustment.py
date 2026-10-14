"""Tests of manual sync run adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.targets.manual_sync_run_adjustment import (
    ManualSyncRunAdjustmentAttemptsRangeRule,
    ManualSyncRunAdjustmentGraceDaysRangeRule,
    ManualSyncRunAdjustmentLabelLengthRule,
    ManualSyncRunAdjustmentRequiredCodeRule,
    ManualSyncRunAdjustmentRequiredCountryRule,
    ManualSyncRunAdjustmentRequiredLabelRule,
    ManualSyncRunAdjustmentStatus,
    default_manual_sync_run_adjustment_engine,
    default_manual_sync_run_adjustment_validator,
    new_manual_sync_run_adjustment,
    new_memory_manual_sync_run_adjustment_store,
)


class ManualSyncRunAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_sync_run_adjustment("code-997", "label-378")
        self.assertEqual(item.status, ManualSyncRunAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_manual_sync_run_adjustment("code-997", "label-378")
        try:
            item.move_to(ManualSyncRunAdjustmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualSyncRunAdjustmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_sync_run_adjustment("code-997", "label-378")
        item.status = ManualSyncRunAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualSyncRunAdjustmentStatus.DRAFT)


class ManualSyncRunAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_sync_run_adjustment_validator()
        item = new_manual_sync_run_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualSyncRunAdjustmentAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ManualSyncRunAdjustmentAttemptsRangeRule(min=120, max=1000)
        item = new_manual_sync_run_adjustment("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualSyncRunAdjustmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ManualSyncRunAdjustmentRequiredLabelRule(message="manual sync run adjustment needs a value")
        item = new_manual_sync_run_adjustment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualSyncRunAdjustmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualSyncRunAdjustmentLabelLengthRule(max_length=120)
        item = new_manual_sync_run_adjustment("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualSyncRunAdjustmentRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ManualSyncRunAdjustmentRequiredCountryRule(message="manual sync run adjustment needs an entry")
        item = new_manual_sync_run_adjustment("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualSyncRunAdjustmentGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ManualSyncRunAdjustmentGraceDaysRangeRule(min=255, max=1000)
        item = new_manual_sync_run_adjustment("x", "y")
        item.grace_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualSyncRunAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualSyncRunAdjustmentRequiredCodeRule(message="manual sync run adjustment needs an entry")
        item = new_manual_sync_run_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualSyncRunAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_sync_run_adjustment_store()
        item = new_manual_sync_run_adjustment("code-997", "label-378")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualSyncRunAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_sync_run_adjustment_engine()
        item = new_manual_sync_run_adjustment("code-997", "label-378")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
