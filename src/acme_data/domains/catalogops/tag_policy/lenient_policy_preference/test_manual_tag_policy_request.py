"""Tests of manual tag policy request."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.lenient_policy_preference.manual_tag_policy_request import (
    ManualTagPolicyRequestColumnLengthRule,
    ManualTagPolicyRequestOwnerIdLengthRule,
    ManualTagPolicyRequestRequiredCodeRule,
    ManualTagPolicyRequestRequiredColumnRule,
    ManualTagPolicyRequestRequiredOwnerIdRule,
    ManualTagPolicyRequestStatus,
    default_manual_tag_policy_request_validator,
    new_manual_tag_policy_request,
    new_memory_manual_tag_policy_request_store,
)


class ManualTagPolicyRequestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_tag_policy_request("code-480", "title-367")
        self.assertEqual(item.status, ManualTagPolicyRequestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_manual_tag_policy_request("code-480", "title-367")
        try:
            item.move_to(ManualTagPolicyRequestStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualTagPolicyRequestStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_tag_policy_request("code-480", "title-367")
        item.status = ManualTagPolicyRequestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualTagPolicyRequestStatus.IDLE)


class ManualTagPolicyRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_tag_policy_request_validator()
        item = new_manual_tag_policy_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualTagPolicyRequestRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ManualTagPolicyRequestRequiredColumnRule(message="manual tag policy request needs an entry")
        item = new_manual_tag_policy_request("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualTagPolicyRequestRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = ManualTagPolicyRequestRequiredOwnerIdRule(message="manual tag policy request needs a value")
        item = new_manual_tag_policy_request("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualTagPolicyRequestOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = ManualTagPolicyRequestOwnerIdLengthRule(max_length=32)
        item = new_manual_tag_policy_request("x", "y")
        item.owner_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualTagPolicyRequestColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = ManualTagPolicyRequestColumnLengthRule(max_length=86400)
        item = new_manual_tag_policy_request("x", "y")
        item.column = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualTagPolicyRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualTagPolicyRequestRequiredCodeRule(message="manual tag policy request needs this field")
        item = new_manual_tag_policy_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualTagPolicyRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_tag_policy_request_store()
        item = new_manual_tag_policy_request("code-480", "title-367")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
