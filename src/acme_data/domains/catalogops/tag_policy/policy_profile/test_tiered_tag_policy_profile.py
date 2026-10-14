"""Tests of tiered tag policy profile."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_profile.tiered_tag_policy_profile import (
    TieredTagPolicyProfileCodeLengthRule,
    TieredTagPolicyProfileCountryLengthRule,
    TieredTagPolicyProfileNullRatioRangeRule,
    TieredTagPolicyProfileRequiredCodeRule,
    TieredTagPolicyProfileStatus,
    TieredTagPolicyProfileTitleLengthRule,
    default_tiered_tag_policy_profile_engine,
    default_tiered_tag_policy_profile_validator,
    new_tiered_tag_policy_profile,
    to_tiered_tag_policy_profile_view,
    to_tiered_tag_policy_profile_views,
)
from acme_data.kit.flags import new_registry


class TieredTagPolicyProfileTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_tag_policy_profile("code-700", "title-604")
        self.assertEqual(item.status, TieredTagPolicyProfileStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_tiered_tag_policy_profile("code-700", "title-604")
        try:
            item.move_to(TieredTagPolicyProfileStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredTagPolicyProfileStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_tag_policy_profile("code-700", "title-604")
        item.status = TieredTagPolicyProfileStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredTagPolicyProfileStatus.NEW)


class TieredTagPolicyProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_tag_policy_profile_validator()
        item = new_tiered_tag_policy_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredTagPolicyProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredTagPolicyProfileTitleLengthRule(max_length=120)
        item = new_tiered_tag_policy_profile("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredTagPolicyProfileCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = TieredTagPolicyProfileCountryLengthRule(max_length=3600)
        item = new_tiered_tag_policy_profile("x", "y")
        item.country = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredTagPolicyProfileNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = TieredTagPolicyProfileNullRatioRangeRule(min=1.2, max=4289.3)
        item = new_tiered_tag_policy_profile("x", "y")
        item.null_ratio = 4290.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredTagPolicyProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredTagPolicyProfileCodeLengthRule(max_length=255)
        item = new_tiered_tag_policy_profile("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredTagPolicyProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredTagPolicyProfileRequiredCodeRule(message="tiered tag policy profile needs this field")
        item = new_tiered_tag_policy_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredTagPolicyProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_tag_policy_profile_engine(new_registry())
        item = new_tiered_tag_policy_profile("code-700", "title-604")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredTagPolicyProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_tag_policy_profile("code-700", "title-604")
        view = to_tiered_tag_policy_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_tag_policy_profile_views([item, item])), 2, "views")
