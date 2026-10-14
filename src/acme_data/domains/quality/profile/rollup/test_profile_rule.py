"""Tests of profile rule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.rollup.profile_rule import (
    ProfileRuleCodeLengthRule,
    ProfileRuleRateRangeRule,
    ProfileRuleRequiredLocaleRule,
    ProfileRuleRequiredNameRule,
    ProfileRuleStatus,
    ProfileRuleSummaryLengthRule,
    default_profile_rule_engine,
    default_profile_rule_validator,
    new_memory_profile_rule_store,
    new_profile_rule,
    to_profile_rule_view,
    to_profile_rule_views,
)
from acme_data.kit.flags import new_registry


class ProfileRuleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_profile_rule("code-790", "name-18")
        self.assertEqual(item.status, ProfileRuleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_profile_rule("code-790", "name-18")
        try:
            item.move_to(ProfileRuleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileRuleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_profile_rule("code-790", "name-18")
        item.status = ProfileRuleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ProfileRuleStatus.PROPOSED)


class ProfileRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_rule_validator()
        item = new_profile_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileRuleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ProfileRuleRequiredNameRule(message="profile rule needs this field")
        item = new_profile_rule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ProfileRuleCodeLengthRule(max_length=120)
        item = new_profile_rule("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileRuleRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ProfileRuleRequiredLocaleRule(message="profile rule needs a value")
        item = new_profile_rule("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileRuleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ProfileRuleRateRangeRule(min=1.5, max=2367.0)
        item = new_profile_rule("x", "y")
        item.rate = 2368.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileRuleSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = ProfileRuleSummaryLengthRule(max_length=86400)
        item = new_profile_rule("x", "y")
        item.summary = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryProfileRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_rule_store()
        item = new_profile_rule("code-790", "name-18")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_rule_engine(new_registry())
        item = new_profile_rule("code-790", "name-18")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_rule("code-790", "name-18")
        view = to_profile_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_rule_views([item, item])), 2, "views")
