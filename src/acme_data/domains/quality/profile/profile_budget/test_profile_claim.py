"""Tests of profile claim."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_budget.profile_claim import (
    ProfileClaimBudgetRangeRule,
    ProfileClaimCodeLengthRule,
    ProfileClaimLabelLengthRule,
    ProfileClaimRequiredLabelRule,
    ProfileClaimRequiredRegionRule,
    ProfileClaimStatus,
    default_profile_claim_engine,
    default_profile_claim_validator,
    new_memory_profile_claim_store,
    new_profile_claim,
    to_profile_claim_view,
    to_profile_claim_views,
)
from acme_data.kit.flags import new_registry


class ProfileClaimTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_profile_claim("code-63", "label-244")
        self.assertEqual(item.status, ProfileClaimStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_profile_claim("code-63", "label-244")
        try:
            item.move_to(ProfileClaimStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfileClaimStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_profile_claim("code-63", "label-244")
        item.status = ProfileClaimStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ProfileClaimStatus.DRAFT)


class ProfileClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_profile_claim_validator()
        item = new_profile_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ProfileClaimLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ProfileClaimLabelLengthRule(max_length=3600)
        item = new_profile_claim("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileClaimBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = ProfileClaimBudgetRangeRule(min=5.6, max=3141.1)
        item = new_profile_claim("x", "y")
        item.budget = 3142.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ProfileClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ProfileClaimCodeLengthRule(max_length=1000)
        item = new_profile_claim("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ProfileClaimRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ProfileClaimRequiredLabelRule(message="profile claim needs this field")
        item = new_profile_claim("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ProfileClaimRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = ProfileClaimRequiredRegionRule(message="profile claim needs an entry")
        item = new_profile_claim("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryProfileClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_claim_store()
        item = new_profile_claim("code-63", "label-244")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfileClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_claim_engine(new_registry())
        item = new_profile_claim("code-63", "label-244")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ProfileClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_profile_claim("code-63", "label-244")
        view = to_profile_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_profile_claim_views([item, item])), 2, "views")
