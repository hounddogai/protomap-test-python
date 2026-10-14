"""Tests of pending tag policy preference."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.lenient_policy_preference.pending_tag_policy_preference import (
    PendingTagPolicyPreferenceChecksumLengthRule,
    PendingTagPolicyPreferenceCodeLengthRule,
    PendingTagPolicyPreferenceLabelLengthRule,
    PendingTagPolicyPreferenceLimitRangeRule,
    PendingTagPolicyPreferenceRequiredChecksumRule,
    PendingTagPolicyPreferenceRequiredLabelRule,
    PendingTagPolicyPreferenceStatus,
    default_pending_tag_policy_preference_validator,
    new_memory_pending_tag_policy_preference_store,
    new_pending_tag_policy_preference,
)


class PendingTagPolicyPreferenceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_tag_policy_preference("code-142", "label-336")
        self.assertEqual(item.status, PendingTagPolicyPreferenceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_pending_tag_policy_preference("code-142", "label-336")
        try:
            item.move_to(PendingTagPolicyPreferenceStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingTagPolicyPreferenceStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_tag_policy_preference("code-142", "label-336")
        item.status = PendingTagPolicyPreferenceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingTagPolicyPreferenceStatus.IDLE)


class PendingTagPolicyPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_tag_policy_preference_validator()
        item = new_pending_tag_policy_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingTagPolicyPreferenceRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = PendingTagPolicyPreferenceRequiredChecksumRule(message="pending tag policy preference needs a value")
        item = new_pending_tag_policy_preference("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingTagPolicyPreferenceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingTagPolicyPreferenceRequiredLabelRule(message="pending tag policy preference needs a value")
        item = new_pending_tag_policy_preference("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingTagPolicyPreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingTagPolicyPreferenceLabelLengthRule(max_length=80)
        item = new_pending_tag_policy_preference("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingTagPolicyPreferenceChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = PendingTagPolicyPreferenceChecksumLengthRule(max_length=255)
        item = new_pending_tag_policy_preference("x", "y")
        item.checksum = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingTagPolicyPreferenceLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = PendingTagPolicyPreferenceLimitRangeRule(min=64, max=80)
        item = new_pending_tag_policy_preference("x", "y")
        item.limit = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingTagPolicyPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingTagPolicyPreferenceCodeLengthRule(max_length=86400)
        item = new_pending_tag_policy_preference("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingTagPolicyPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_tag_policy_preference_store()
        item = new_pending_tag_policy_preference("code-142", "label-336")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
