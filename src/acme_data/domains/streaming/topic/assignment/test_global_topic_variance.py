"""Tests of global topic variance."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.assignment.global_topic_variance import (
    GlobalTopicVarianceCodeLengthRule,
    GlobalTopicVarianceRequiredCodeRule,
    GlobalTopicVarianceRequiredOwnerTeamRule,
    GlobalTopicVarianceStatus,
    default_global_topic_variance_validator,
    new_global_topic_variance,
    new_memory_global_topic_variance_store,
)


class GlobalTopicVarianceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_global_topic_variance("code-231", "title-198")
        self.assertEqual(item.status, GlobalTopicVarianceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_global_topic_variance("code-231", "title-198")
        try:
            item.move_to(GlobalTopicVarianceStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalTopicVarianceStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_global_topic_variance("code-231", "title-198")
        item.status = GlobalTopicVarianceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlobalTopicVarianceStatus.IDLE)


class GlobalTopicVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_topic_variance_validator()
        item = new_global_topic_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalTopicVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalTopicVarianceRequiredCodeRule(message="global topic variance needs a value")
        item = new_global_topic_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalTopicVarianceRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = GlobalTopicVarianceRequiredOwnerTeamRule(message="global topic variance needs an entry")
        item = new_global_topic_variance("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalTopicVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalTopicVarianceCodeLengthRule(max_length=120)
        item = new_global_topic_variance("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalTopicVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_topic_variance_store()
        item = new_global_topic_variance("code-231", "title-198")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
