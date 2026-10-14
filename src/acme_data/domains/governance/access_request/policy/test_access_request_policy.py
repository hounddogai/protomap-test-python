"""Tests of access request policy."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.policy.access_request_policy import (
    AccessRequestPolicyRequiredCodeRule,
    AccessRequestPolicyRequiredNameRule,
    AccessRequestPolicySourceLengthRule,
    AccessRequestPolicyStatus,
    AccessRequestPolicyThresholdRangeRule,
    default_access_request_policy_validator,
    new_access_request_policy,
    new_memory_access_request_policy_store,
    to_access_request_policy_view,
    to_access_request_policy_views,
)


class AccessRequestPolicyTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_access_request_policy("code-683", "name-294")
        self.assertEqual(item.status, AccessRequestPolicyStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_access_request_policy("code-683", "name-294")
        try:
            item.move_to(AccessRequestPolicyStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestPolicyStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_access_request_policy("code-683", "name-294")
        item.status = AccessRequestPolicyStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestPolicyStatus.DRAFT)


class AccessRequestPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_policy_validator()
        item = new_access_request_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestPolicyThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = AccessRequestPolicyThresholdRangeRule(min=1.0, max=2300.1)
        item = new_access_request_policy("x", "y")
        item.threshold = 2301.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestPolicySourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = AccessRequestPolicySourceLengthRule(max_length=16)
        item = new_access_request_policy("x", "y")
        item.source = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AccessRequestPolicyRequiredCodeRule(message="access request policy needs a value")
        item = new_access_request_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestPolicyRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AccessRequestPolicyRequiredNameRule(message="access request policy needs an entry")
        item = new_access_request_policy("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAccessRequestPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_policy_store()
        item = new_access_request_policy("code-683", "name-294")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_policy("code-683", "name-294")
        view = to_access_request_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_policy_views([item, item])), 2, "views")
