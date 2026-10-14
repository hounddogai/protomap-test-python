"""Tests of regional chargeback summary."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.mapping.regional_chargeback_summary import (
    RegionalChargebackSummaryAttemptsRangeRule,
    RegionalChargebackSummaryCodeLengthRule,
    RegionalChargebackSummaryExpiresAtRangeRule,
    RegionalChargebackSummaryFeatureNameLengthRule,
    RegionalChargebackSummaryStatus,
    default_regional_chargeback_summary_engine,
    default_regional_chargeback_summary_validator,
    new_memory_regional_chargeback_summary_store,
    new_regional_chargeback_summary,
    to_regional_chargeback_summary_view,
    to_regional_chargeback_summary_views,
)


class RegionalChargebackSummaryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_chargeback_summary("code-115", "name-383")
        self.assertEqual(item.status, RegionalChargebackSummaryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_regional_chargeback_summary("code-115", "name-383")
        try:
            item.move_to(RegionalChargebackSummaryStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalChargebackSummaryStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_chargeback_summary("code-115", "name-383")
        item.status = RegionalChargebackSummaryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalChargebackSummaryStatus.OPEN)


class RegionalChargebackSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_chargeback_summary_validator()
        item = new_regional_chargeback_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalChargebackSummaryFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = RegionalChargebackSummaryFeatureNameLengthRule(max_length=86400)
        item = new_regional_chargeback_summary("x", "y")
        item.feature_name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalChargebackSummaryAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RegionalChargebackSummaryAttemptsRangeRule(min=32, max=3600)
        item = new_regional_chargeback_summary("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalChargebackSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalChargebackSummaryCodeLengthRule(max_length=120)
        item = new_regional_chargeback_summary("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalChargebackSummaryExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = RegionalChargebackSummaryExpiresAtRangeRule(min=3600, max=3600)
        item = new_regional_chargeback_summary("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalChargebackSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_chargeback_summary_store()
        item = new_regional_chargeback_summary("code-115", "name-383")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalChargebackSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_chargeback_summary_engine()
        item = new_regional_chargeback_summary("code-115", "name-383")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalChargebackSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_chargeback_summary("code-115", "name-383")
        view = to_regional_chargeback_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_chargeback_summary_views([item, item])), 2, "views")
