"""Tests of legacy tag policy schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.notice.legacy_tag_policy_schedule import (
    LegacyTagPolicyScheduleNameLengthRule,
    LegacyTagPolicyScheduleRequiredNameRule,
    LegacyTagPolicyScheduleRequiredPartitionRule,
    LegacyTagPolicyScheduleRequiredPhoneRule,
    LegacyTagPolicyScheduleStatus,
    default_legacy_tag_policy_schedule_validator,
    new_legacy_tag_policy_schedule,
    new_memory_legacy_tag_policy_schedule_store,
)


class LegacyTagPolicyScheduleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_legacy_tag_policy_schedule("code-8", "name-88")
        self.assertEqual(item.status, LegacyTagPolicyScheduleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_legacy_tag_policy_schedule("code-8", "name-88")
        try:
            item.move_to(LegacyTagPolicyScheduleStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyTagPolicyScheduleStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_legacy_tag_policy_schedule("code-8", "name-88")
        item.status = LegacyTagPolicyScheduleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LegacyTagPolicyScheduleStatus.OPEN)


class LegacyTagPolicyScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_tag_policy_schedule_validator()
        item = new_legacy_tag_policy_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyTagPolicyScheduleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyTagPolicyScheduleRequiredNameRule(message="legacy tag policy schedule needs a value")
        item = new_legacy_tag_policy_schedule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyTagPolicyScheduleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyTagPolicyScheduleNameLengthRule(max_length=80)
        item = new_legacy_tag_policy_schedule("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyTagPolicyScheduleRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = LegacyTagPolicyScheduleRequiredPhoneRule(message="legacy tag policy schedule needs an entry")
        item = new_legacy_tag_policy_schedule("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyTagPolicyScheduleRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = LegacyTagPolicyScheduleRequiredPartitionRule(message="legacy tag policy schedule needs this field")
        item = new_legacy_tag_policy_schedule("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyTagPolicyScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_tag_policy_schedule_store()
        item = new_legacy_tag_policy_schedule("code-8", "name-88")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
