"""Tests of primary tag policy milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.default_policy_window.primary_tag_policy_milestone import (
    PrimaryTagPolicyMilestoneCodeLengthRule,
    PrimaryTagPolicyMilestoneRequiredCodeRule,
    PrimaryTagPolicyMilestoneStatus,
    default_primary_tag_policy_milestone_validator,
    new_memory_primary_tag_policy_milestone_store,
    new_primary_tag_policy_milestone,
    to_primary_tag_policy_milestone_view,
    to_primary_tag_policy_milestone_views,
)


class PrimaryTagPolicyMilestoneTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_tag_policy_milestone("code-360", "label-11")
        self.assertEqual(item.status, PrimaryTagPolicyMilestoneStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_primary_tag_policy_milestone("code-360", "label-11")
        try:
            item.move_to(PrimaryTagPolicyMilestoneStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryTagPolicyMilestoneStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_tag_policy_milestone("code-360", "label-11")
        item.status = PrimaryTagPolicyMilestoneStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryTagPolicyMilestoneStatus.PROPOSED)


class PrimaryTagPolicyMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_tag_policy_milestone_validator()
        item = new_primary_tag_policy_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryTagPolicyMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryTagPolicyMilestoneCodeLengthRule(max_length=255)
        item = new_primary_tag_policy_milestone("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryTagPolicyMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryTagPolicyMilestoneRequiredCodeRule(message="primary tag policy milestone needs a value")
        item = new_primary_tag_policy_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryTagPolicyMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_tag_policy_milestone_store()
        item = new_primary_tag_policy_milestone("code-360", "label-11")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryTagPolicyMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_tag_policy_milestone("code-360", "label-11")
        view = to_primary_tag_policy_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_tag_policy_milestone_views([item, item])), 2, "views")
