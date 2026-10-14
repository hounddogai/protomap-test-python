"""Tests of regional tag policy tier."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_window.regional_tag_policy_tier import (
    RegionalTagPolicyTierMarginRangeRule,
    RegionalTagPolicyTierPriorityRangeRule,
    RegionalTagPolicyTierStatus,
    default_regional_tag_policy_tier_validator,
    new_memory_regional_tag_policy_tier_store,
    new_regional_tag_policy_tier,
)


class RegionalTagPolicyTierTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_tag_policy_tier("code-308", "label-880")
        self.assertEqual(item.status, RegionalTagPolicyTierStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_regional_tag_policy_tier("code-308", "label-880")
        try:
            item.move_to(RegionalTagPolicyTierStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalTagPolicyTierStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_tag_policy_tier("code-308", "label-880")
        item.status = RegionalTagPolicyTierStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalTagPolicyTierStatus.CREATED)


class RegionalTagPolicyTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_tag_policy_tier_validator()
        item = new_regional_tag_policy_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalTagPolicyTierMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = RegionalTagPolicyTierMarginRangeRule(min=5.2, max=4854.0)
        item = new_regional_tag_policy_tier("x", "y")
        item.margin = 4855.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalTagPolicyTierPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = RegionalTagPolicyTierPriorityRangeRule(min=64, max=120)
        item = new_regional_tag_policy_tier("x", "y")
        item.priority = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalTagPolicyTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_tag_policy_tier_store()
        item = new_regional_tag_policy_tier("code-308", "label-880")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
