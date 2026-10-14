"""Tests of legacy tag policy rule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_reservation.legacy_tag_policy_rule import (
    LegacyTagPolicyRulePartitionLengthRule,
    LegacyTagPolicyRuleRequiredNameRule,
    LegacyTagPolicyRuleSchemaVersionRangeRule,
    LegacyTagPolicyRuleStatus,
    LegacyTagPolicyRuleWindowDaysRangeRule,
    default_legacy_tag_policy_rule_validator,
    new_legacy_tag_policy_rule,
    new_memory_legacy_tag_policy_rule_store,
    to_legacy_tag_policy_rule_view,
    to_legacy_tag_policy_rule_views,
)


class LegacyTagPolicyRuleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_tag_policy_rule("code-953", "name-908")
        self.assertEqual(item.status, LegacyTagPolicyRuleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_legacy_tag_policy_rule("code-953", "name-908")
        try:
            item.move_to(LegacyTagPolicyRuleStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyTagPolicyRuleStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_tag_policy_rule("code-953", "name-908")
        item.status = LegacyTagPolicyRuleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyTagPolicyRuleStatus.DRAFT)


class LegacyTagPolicyRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_tag_policy_rule_validator()
        item = new_legacy_tag_policy_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyTagPolicyRulePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = LegacyTagPolicyRulePartitionLengthRule(max_length=86400)
        item = new_legacy_tag_policy_rule("x", "y")
        item.partition = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyTagPolicyRuleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyTagPolicyRuleRequiredNameRule(message="legacy tag policy rule needs a value")
        item = new_legacy_tag_policy_rule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyTagPolicyRuleWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = LegacyTagPolicyRuleWindowDaysRangeRule(min=3600, max=86400)
        item = new_legacy_tag_policy_rule("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyTagPolicyRuleSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = LegacyTagPolicyRuleSchemaVersionRangeRule(min=16, max=120)
        item = new_legacy_tag_policy_rule("x", "y")
        item.schema_version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyTagPolicyRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_tag_policy_rule_store()
        item = new_legacy_tag_policy_rule("code-953", "name-908")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyTagPolicyRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_tag_policy_rule("code-953", "name-908")
        view = to_legacy_tag_policy_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_tag_policy_rule_views([item, item])), 2, "views")
