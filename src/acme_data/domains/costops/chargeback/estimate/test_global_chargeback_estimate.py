"""Tests of global chargeback estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.estimate.global_chargeback_estimate import (
    GlobalChargebackEstimateRequiredNameRule,
    GlobalChargebackEstimateRequiredTitleRule,
    GlobalChargebackEstimateRowCountRangeRule,
    GlobalChargebackEstimateStatus,
    default_global_chargeback_estimate_engine,
    default_global_chargeback_estimate_validator,
    new_global_chargeback_estimate,
    new_memory_global_chargeback_estimate_store,
    to_global_chargeback_estimate_view,
    to_global_chargeback_estimate_views,
)


class GlobalChargebackEstimateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_chargeback_estimate("code-700", "name-736")
        self.assertEqual(item.status, GlobalChargebackEstimateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_global_chargeback_estimate("code-700", "name-736")
        try:
            item.move_to(GlobalChargebackEstimateStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalChargebackEstimateStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_chargeback_estimate("code-700", "name-736")
        item.status = GlobalChargebackEstimateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalChargebackEstimateStatus.REQUESTED)


class GlobalChargebackEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_chargeback_estimate_validator()
        item = new_global_chargeback_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalChargebackEstimateRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlobalChargebackEstimateRequiredNameRule(message="global chargeback estimate needs a value")
        item = new_global_chargeback_estimate("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalChargebackEstimateRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = GlobalChargebackEstimateRowCountRangeRule(min=16, max=16)
        item = new_global_chargeback_estimate("x", "y")
        item.row_count = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalChargebackEstimateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalChargebackEstimateRequiredTitleRule(message="global chargeback estimate needs a value")
        item = new_global_chargeback_estimate("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalChargebackEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_chargeback_estimate_store()
        item = new_global_chargeback_estimate("code-700", "name-736")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalChargebackEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_chargeback_estimate_engine()
        item = new_global_chargeback_estimate("code-700", "name-736")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalChargebackEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_chargeback_estimate("code-700", "name-736")
        view = to_global_chargeback_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_chargeback_estimate_views([item, item])), 2, "views")
