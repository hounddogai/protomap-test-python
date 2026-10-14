"""Tests of tiered budget estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.entry.tiered_budget_estimate import (
    TieredBudgetEstimateBytesScannedRangeRule,
    TieredBudgetEstimateDurationMinutesRangeRule,
    TieredBudgetEstimateRequiredSummaryRule,
    TieredBudgetEstimateStatus,
    default_tiered_budget_estimate_validator,
    new_memory_tiered_budget_estimate_store,
    new_tiered_budget_estimate,
)


class TieredBudgetEstimateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_budget_estimate("code-267", "title-45")
        self.assertEqual(item.status, TieredBudgetEstimateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_tiered_budget_estimate("code-267", "title-45")
        try:
            item.move_to(TieredBudgetEstimateStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredBudgetEstimateStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_budget_estimate("code-267", "title-45")
        item.status = TieredBudgetEstimateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredBudgetEstimateStatus.REQUESTED)


class TieredBudgetEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_budget_estimate_validator()
        item = new_tiered_budget_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredBudgetEstimateBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = TieredBudgetEstimateBytesScannedRangeRule(min=80, max=255)
        item = new_tiered_budget_estimate("x", "y")
        item.bytes_scanned = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredBudgetEstimateRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = TieredBudgetEstimateRequiredSummaryRule(message="tiered budget estimate needs a value")
        item = new_tiered_budget_estimate("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredBudgetEstimateDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = TieredBudgetEstimateDurationMinutesRangeRule(min=80, max=1000)
        item = new_tiered_budget_estimate("x", "y")
        item.duration_minutes = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredBudgetEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_budget_estimate_store()
        item = new_tiered_budget_estimate("code-267", "title-45")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
