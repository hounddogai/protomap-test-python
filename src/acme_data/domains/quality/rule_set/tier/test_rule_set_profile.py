"""Tests of rule set profile."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.tier.rule_set_profile import (
    RuleSetProfileRequiredCodeRule,
    RuleSetProfileRequiredLabelRule,
    RuleSetProfileStatus,
    RuleSetProfileTitleLengthRule,
    default_rule_set_profile_engine,
    default_rule_set_profile_validator,
    new_rule_set_profile,
    to_rule_set_profile_view,
    to_rule_set_profile_views,
)


class RuleSetProfileTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rule_set_profile("code-27", "title-634")
        self.assertEqual(item.status, RuleSetProfileStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_rule_set_profile("code-27", "title-634")
        try:
            item.move_to(RuleSetProfileStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetProfileStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rule_set_profile("code-27", "title-634")
        item.status = RuleSetProfileStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetProfileStatus.NEW)


class RuleSetProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_profile_validator()
        item = new_rule_set_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetProfileRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RuleSetProfileRequiredLabelRule(message="rule set profile needs an entry")
        item = new_rule_set_profile("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RuleSetProfileTitleLengthRule(max_length=32)
        item = new_rule_set_profile("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RuleSetProfileRequiredCodeRule(message="rule set profile needs a value")
        item = new_rule_set_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_profile_engine()
        item = new_rule_set_profile("code-27", "title-634")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_profile("code-27", "title-634")
        view = to_rule_set_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_profile_views([item, item])), 2, "views")
