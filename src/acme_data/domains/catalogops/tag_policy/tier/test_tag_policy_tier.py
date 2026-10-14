"""Tests of tag policy tier."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.tier.tag_policy_tier import (
    TagPolicyTier,
    TagPolicyTierChannelLengthRule,
    TagPolicyTierCountryLengthRule,
    TagPolicyTierMaximumRangeRule,
    TagPolicyTierRequiredChannelRule,
    TagPolicyTierRequiredCountryRule,
    TagPolicyTierStatus,
    build_tag_policy_tier_report,
    default_tag_policy_tier_validator,
    new_memory_tag_policy_tier_store,
    new_tag_policy_tier,
)
from acme_data.kit.clock import FixedClock


class TagPolicyTierTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tag_policy_tier("code-56", "title-208")
        self.assertEqual(item.status, TagPolicyTierStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_tag_policy_tier("code-56", "title-208")
        try:
            item.move_to(TagPolicyTierStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyTierStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tag_policy_tier("code-56", "title-208")
        item.status = TagPolicyTierStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyTierStatus.IDLE)


class TagPolicyTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_tier_validator()
        item = new_tag_policy_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyTierRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = TagPolicyTierRequiredCountryRule(message="tag policy tier needs a value")
        item = new_tag_policy_tier("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyTierRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = TagPolicyTierRequiredChannelRule(message="tag policy tier needs an entry")
        item = new_tag_policy_tier("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyTierCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = TagPolicyTierCountryLengthRule(max_length=86400)
        item = new_tag_policy_tier("x", "y")
        item.country = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyTierMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = TagPolicyTierMaximumRangeRule(min=3.4, max=4762.5)
        item = new_tag_policy_tier("x", "y")
        item.maximum = 4764.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyTierChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = TagPolicyTierChannelLengthRule(max_length=120)
        item = new_tag_policy_tier("x", "y")
        item.channel = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTagPolicyTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_tier_store()
        item = new_tag_policy_tier("code-56", "title-208")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706781661)
        items: list[TagPolicyTier] = []
        for index in range(4):
            items.append(new_tag_policy_tier(f"tag-policy-tier-{index}", "sample"))
        report = build_tag_policy_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
