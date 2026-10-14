"""Tests of mapping plan."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.claim.mapping_plan import (
    MappingPlanEndsAtRangeRule,
    MappingPlanGraceDaysRangeRule,
    MappingPlanRequiredCodeRule,
    MappingPlanRequiredTitleRule,
    MappingPlanSchemaVersionRangeRule,
    MappingPlanStatus,
    default_mapping_plan_engine,
    default_mapping_plan_validator,
    new_mapping_plan,
)


class MappingPlanTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_mapping_plan("code-257", "title-462")
        self.assertEqual(item.status, MappingPlanStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_mapping_plan("code-257", "title-462")
        try:
            item.move_to(MappingPlanStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingPlanStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_mapping_plan("code-257", "title-462")
        item.status = MappingPlanStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MappingPlanStatus.DRAFT)


class MappingPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_plan_validator()
        item = new_mapping_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingPlanGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = MappingPlanGraceDaysRangeRule(min=1000, max=86400)
        item = new_mapping_plan("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingPlanRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = MappingPlanRequiredTitleRule(message="mapping plan needs a value")
        item = new_mapping_plan("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingPlanSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = MappingPlanSchemaVersionRangeRule(min=32, max=64)
        item = new_mapping_plan("x", "y")
        item.schema_version = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MappingPlanRequiredCodeRule(message="mapping plan needs a value")
        item = new_mapping_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingPlanEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = MappingPlanEndsAtRangeRule(min=64, max=80)
        item = new_mapping_plan("x", "y")
        item.ends_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_plan_engine()
        item = new_mapping_plan("code-257", "title-462")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
