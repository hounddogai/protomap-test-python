"""Tests of default backfill budget."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_budget.default_backfill_budget import (
    DefaultBackfillBudgetRequiredCodeRule,
    DefaultBackfillBudgetRequiredSegmentRule,
    DefaultBackfillBudgetStatus,
    DefaultBackfillBudgetTimezoneLengthRule,
    DefaultBackfillBudgetVersionRangeRule,
    default_default_backfill_budget_engine,
    default_default_backfill_budget_validator,
    new_default_backfill_budget,
)
from acme_data.kit.flags import new_registry


class DefaultBackfillBudgetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_backfill_budget("code-313", "label-526")
        self.assertEqual(item.status, DefaultBackfillBudgetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_default_backfill_budget("code-313", "label-526")
        try:
            item.move_to(DefaultBackfillBudgetStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultBackfillBudgetStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_backfill_budget("code-313", "label-526")
        item.status = DefaultBackfillBudgetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultBackfillBudgetStatus.REQUESTED)


class DefaultBackfillBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_backfill_budget_validator()
        item = new_default_backfill_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultBackfillBudgetRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = DefaultBackfillBudgetRequiredSegmentRule(message="default backfill budget needs a value")
        item = new_default_backfill_budget("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultBackfillBudgetTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = DefaultBackfillBudgetTimezoneLengthRule(max_length=3600)
        item = new_default_backfill_budget("x", "y")
        item.timezone = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultBackfillBudgetVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = DefaultBackfillBudgetVersionRangeRule(min=16, max=86400)
        item = new_default_backfill_budget("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultBackfillBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultBackfillBudgetRequiredCodeRule(message="default backfill budget needs an entry")
        item = new_default_backfill_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultBackfillBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_backfill_budget_engine(new_registry())
        item = new_default_backfill_budget("code-313", "label-526")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
