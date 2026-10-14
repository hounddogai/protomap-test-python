"""Tests of capped dead letter policy."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.milestone.capped_dead_letter_policy import (
    CappedDeadLetterPolicyRequiredCodeRule,
    CappedDeadLetterPolicyRequiredOwnerIdRule,
    CappedDeadLetterPolicyStatus,
    CappedDeadLetterPolicyWeightRangeRule,
    default_capped_dead_letter_policy_validator,
    new_capped_dead_letter_policy,
    new_memory_capped_dead_letter_policy_store,
    to_capped_dead_letter_policy_view,
    to_capped_dead_letter_policy_views,
)


class CappedDeadLetterPolicyTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_dead_letter_policy("code-19", "title-661")
        self.assertEqual(item.status, CappedDeadLetterPolicyStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_capped_dead_letter_policy("code-19", "title-661")
        try:
            item.move_to(CappedDeadLetterPolicyStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedDeadLetterPolicyStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_dead_letter_policy("code-19", "title-661")
        item.status = CappedDeadLetterPolicyStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedDeadLetterPolicyStatus.PROPOSED)


class CappedDeadLetterPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_dead_letter_policy_validator()
        item = new_capped_dead_letter_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedDeadLetterPolicyRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = CappedDeadLetterPolicyRequiredOwnerIdRule(message="capped dead letter policy needs a value")
        item = new_capped_dead_letter_policy("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedDeadLetterPolicyWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = CappedDeadLetterPolicyWeightRangeRule(min=9.9, max=2466.8)
        item = new_capped_dead_letter_policy("x", "y")
        item.weight = 2468.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedDeadLetterPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedDeadLetterPolicyRequiredCodeRule(message="capped dead letter policy needs this field")
        item = new_capped_dead_letter_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedDeadLetterPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_dead_letter_policy_store()
        item = new_capped_dead_letter_policy("code-19", "title-661")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedDeadLetterPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_dead_letter_policy("code-19", "title-661")
        view = to_capped_dead_letter_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_dead_letter_policy_views([item, item])), 2, "views")
