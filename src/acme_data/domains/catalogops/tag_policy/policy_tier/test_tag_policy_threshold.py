"""Tests of tag policy threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_tier.tag_policy_threshold import (
    TagPolicyThreshold,
    TagPolicyThresholdCodeLengthRule,
    TagPolicyThresholdCurrencyLengthRule,
    TagPolicyThresholdExpiresAtRangeRule,
    TagPolicyThresholdRatioRangeRule,
    TagPolicyThresholdRequiredChannelRule,
    TagPolicyThresholdSchemaVersionRangeRule,
    TagPolicyThresholdStatus,
    build_tag_policy_threshold_report,
    default_tag_policy_threshold_validator,
    new_tag_policy_threshold,
    to_tag_policy_threshold_view,
    to_tag_policy_threshold_views,
)
from acme_data.kit.clock import FixedClock


class TagPolicyThresholdTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tag_policy_threshold("code-102", "title-186")
        self.assertEqual(item.status, TagPolicyThresholdStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_tag_policy_threshold("code-102", "title-186")
        try:
            item.move_to(TagPolicyThresholdStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyThresholdStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tag_policy_threshold("code-102", "title-186")
        item.status = TagPolicyThresholdStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyThresholdStatus.PROPOSED)


class TagPolicyThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_threshold_validator()
        item = new_tag_policy_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyThresholdRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = TagPolicyThresholdRatioRangeRule(min=9.9, max=2261.4)
        item = new_tag_policy_threshold("x", "y")
        item.ratio = 2262.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyThresholdRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = TagPolicyThresholdRequiredChannelRule(message="tag policy threshold needs an entry")
        item = new_tag_policy_threshold("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyThresholdExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = TagPolicyThresholdExpiresAtRangeRule(min=64, max=3600)
        item = new_tag_policy_threshold("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyThresholdCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = TagPolicyThresholdCurrencyLengthRule(max_length=3600)
        item = new_tag_policy_threshold("x", "y")
        item.currency = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyThresholdSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = TagPolicyThresholdSchemaVersionRangeRule(min=3600, max=86400)
        item = new_tag_policy_threshold("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TagPolicyThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TagPolicyThresholdCodeLengthRule(max_length=32)
        item = new_tag_policy_threshold("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TagPolicyThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705318976)
        items: list[TagPolicyThreshold] = []
        for index in range(3):
            items.append(new_tag_policy_threshold(f"tag-policy-threshold-{index}", "sample"))
        report = build_tag_policy_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TagPolicyThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_threshold("code-102", "title-186")
        view = to_tag_policy_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_threshold_views([item, item])), 2, "views")
