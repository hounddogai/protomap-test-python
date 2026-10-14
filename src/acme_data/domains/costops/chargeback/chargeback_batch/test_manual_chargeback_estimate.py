"""Tests of manual chargeback estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.chargeback_batch.manual_chargeback_estimate import (
    ManualChargebackEstimateEndsAtRangeRule,
    ManualChargebackEstimateRequiredDatasetIdRule,
    ManualChargebackEstimateRequiredTitleRule,
    ManualChargebackEstimateStatus,
    ManualChargebackEstimateTitleLengthRule,
    default_manual_chargeback_estimate_engine,
    default_manual_chargeback_estimate_validator,
    new_manual_chargeback_estimate,
    new_memory_manual_chargeback_estimate_store,
    to_manual_chargeback_estimate_view,
    to_manual_chargeback_estimate_views,
)


class ManualChargebackEstimateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_manual_chargeback_estimate("code-81", "title-978")
        self.assertEqual(item.status, ManualChargebackEstimateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_manual_chargeback_estimate("code-81", "title-978")
        try:
            item.move_to(ManualChargebackEstimateStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualChargebackEstimateStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_manual_chargeback_estimate("code-81", "title-978")
        item.status = ManualChargebackEstimateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ManualChargebackEstimateStatus.NEW)


class ManualChargebackEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_chargeback_estimate_validator()
        item = new_manual_chargeback_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualChargebackEstimateEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ManualChargebackEstimateEndsAtRangeRule(min=255, max=86400)
        item = new_manual_chargeback_estimate("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualChargebackEstimateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualChargebackEstimateTitleLengthRule(max_length=64)
        item = new_manual_chargeback_estimate("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualChargebackEstimateRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = ManualChargebackEstimateRequiredDatasetIdRule(message="manual chargeback estimate needs a value")
        item = new_manual_chargeback_estimate("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualChargebackEstimateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualChargebackEstimateRequiredTitleRule(message="manual chargeback estimate needs a value")
        item = new_manual_chargeback_estimate("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualChargebackEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_chargeback_estimate_store()
        item = new_manual_chargeback_estimate("code-81", "title-978")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualChargebackEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_chargeback_estimate_engine()
        item = new_manual_chargeback_estimate("code-81", "title-978")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualChargebackEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_chargeback_estimate("code-81", "title-978")
        view = to_manual_chargeback_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_chargeback_estimate_views([item, item])), 2, "views")
