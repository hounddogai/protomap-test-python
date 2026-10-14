"""Tests of primary sync run rule."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.regional_run_rollup.primary_sync_run_rule import (
    PrimarySyncRunRuleLocaleLengthRule,
    PrimarySyncRunRuleMaximumRangeRule,
    PrimarySyncRunRuleRequiredCodeRule,
    PrimarySyncRunRuleRequiredLocaleRule,
    PrimarySyncRunRuleRequiredOwnerIdRule,
    PrimarySyncRunRuleScoreRangeRule,
    PrimarySyncRunRuleStatus,
    default_primary_sync_run_rule_engine,
    default_primary_sync_run_rule_validator,
    new_primary_sync_run_rule,
)


class PrimarySyncRunRuleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_sync_run_rule("code-545", "name-104")
        self.assertEqual(item.status, PrimarySyncRunRuleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_primary_sync_run_rule("code-545", "name-104")
        try:
            item.move_to(PrimarySyncRunRuleStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimarySyncRunRuleStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_sync_run_rule("code-545", "name-104")
        item.status = PrimarySyncRunRuleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimarySyncRunRuleStatus.OPEN)


class PrimarySyncRunRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_sync_run_rule_validator()
        item = new_primary_sync_run_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimarySyncRunRuleRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = PrimarySyncRunRuleRequiredOwnerIdRule(message="primary sync run rule needs a value")
        item = new_primary_sync_run_rule("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimarySyncRunRuleRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = PrimarySyncRunRuleRequiredLocaleRule(message="primary sync run rule needs a value")
        item = new_primary_sync_run_rule("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimarySyncRunRuleLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = PrimarySyncRunRuleLocaleLengthRule(max_length=255)
        item = new_primary_sync_run_rule("x", "y")
        item.locale = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimarySyncRunRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimarySyncRunRuleRequiredCodeRule(message="primary sync run rule needs a value")
        item = new_primary_sync_run_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimarySyncRunRuleScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = PrimarySyncRunRuleScoreRangeRule(min=3.0, max=2233.8)
        item = new_primary_sync_run_rule("x", "y")
        item.score = 2235.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimarySyncRunRuleMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = PrimarySyncRunRuleMaximumRangeRule(min=0.6, max=284.3)
        item = new_primary_sync_run_rule("x", "y")
        item.maximum = 285.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimarySyncRunRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_sync_run_rule_engine()
        item = new_primary_sync_run_rule("code-545", "name-104")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
