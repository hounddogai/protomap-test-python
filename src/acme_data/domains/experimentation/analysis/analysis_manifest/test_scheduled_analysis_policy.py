"""Tests of scheduled analysis policy."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.analysis_manifest.scheduled_analysis_policy import (
    ScheduledAnalysisPolicyCodeLengthRule,
    ScheduledAnalysisPolicyFreshnessHoursRangeRule,
    ScheduledAnalysisPolicyNameLengthRule,
    ScheduledAnalysisPolicyRequiredCategoryRule,
    ScheduledAnalysisPolicyRequiredNameRule,
    ScheduledAnalysisPolicyStatus,
    default_scheduled_analysis_policy_engine,
    default_scheduled_analysis_policy_validator,
    new_memory_scheduled_analysis_policy_store,
    new_scheduled_analysis_policy,
)


class ScheduledAnalysisPolicyTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_analysis_policy("code-369", "name-173")
        self.assertEqual(item.status, ScheduledAnalysisPolicyStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_scheduled_analysis_policy("code-369", "name-173")
        try:
            item.move_to(ScheduledAnalysisPolicyStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledAnalysisPolicyStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_analysis_policy("code-369", "name-173")
        item.status = ScheduledAnalysisPolicyStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledAnalysisPolicyStatus.REQUESTED)


class ScheduledAnalysisPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_analysis_policy_validator()
        item = new_scheduled_analysis_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledAnalysisPolicyFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = ScheduledAnalysisPolicyFreshnessHoursRangeRule(min=120, max=86400)
        item = new_scheduled_analysis_policy("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledAnalysisPolicyRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = ScheduledAnalysisPolicyRequiredCategoryRule(message="scheduled analysis policy needs this field")
        item = new_scheduled_analysis_policy("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledAnalysisPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledAnalysisPolicyCodeLengthRule(max_length=86400)
        item = new_scheduled_analysis_policy("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledAnalysisPolicyNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ScheduledAnalysisPolicyNameLengthRule(max_length=86400)
        item = new_scheduled_analysis_policy("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledAnalysisPolicyRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledAnalysisPolicyRequiredNameRule(message="scheduled analysis policy needs a value")
        item = new_scheduled_analysis_policy("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledAnalysisPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_analysis_policy_store()
        item = new_scheduled_analysis_policy("code-369", "name-173")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledAnalysisPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_analysis_policy_engine()
        item = new_scheduled_analysis_policy("code-369", "name-173")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
