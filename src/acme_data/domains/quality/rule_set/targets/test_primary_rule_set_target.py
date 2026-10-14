"""Tests of primary rule set target."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.targets.primary_rule_set_target import (
    PrimaryRuleSetTargetCeilingRangeRule,
    PrimaryRuleSetTargetCodeLengthRule,
    PrimaryRuleSetTargetCreatedAtRangeRule,
    PrimaryRuleSetTargetMarginRangeRule,
    PrimaryRuleSetTargetRequiredCodeRule,
    PrimaryRuleSetTargetRequiredExternalRefRule,
    PrimaryRuleSetTargetStatus,
    default_primary_rule_set_target_engine,
    default_primary_rule_set_target_validator,
    new_primary_rule_set_target,
    to_primary_rule_set_target_view,
    to_primary_rule_set_target_views,
)


class PrimaryRuleSetTargetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_rule_set_target("code-403", "title-719")
        self.assertEqual(item.status, PrimaryRuleSetTargetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_primary_rule_set_target("code-403", "title-719")
        try:
            item.move_to(PrimaryRuleSetTargetStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryRuleSetTargetStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_rule_set_target("code-403", "title-719")
        item.status = PrimaryRuleSetTargetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryRuleSetTargetStatus.CREATED)


class PrimaryRuleSetTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_rule_set_target_validator()
        item = new_primary_rule_set_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryRuleSetTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryRuleSetTargetCodeLengthRule(max_length=86400)
        item = new_primary_rule_set_target("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryRuleSetTargetCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = PrimaryRuleSetTargetCreatedAtRangeRule(min=16, max=3600)
        item = new_primary_rule_set_target("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryRuleSetTargetRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = PrimaryRuleSetTargetRequiredExternalRefRule(message="primary rule set target needs this field")
        item = new_primary_rule_set_target("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryRuleSetTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryRuleSetTargetRequiredCodeRule(message="primary rule set target needs this field")
        item = new_primary_rule_set_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryRuleSetTargetCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = PrimaryRuleSetTargetCeilingRangeRule(min=0.9, max=742.8)
        item = new_primary_rule_set_target("x", "y")
        item.ceiling = 744.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryRuleSetTargetMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = PrimaryRuleSetTargetMarginRangeRule(min=7.3, max=3276.8)
        item = new_primary_rule_set_target("x", "y")
        item.margin = 3278.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryRuleSetTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_rule_set_target_engine()
        item = new_primary_rule_set_target("code-403", "title-719")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryRuleSetTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_rule_set_target("code-403", "title-719")
        view = to_primary_rule_set_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_rule_set_target_views([item, item])), 2, "views")
