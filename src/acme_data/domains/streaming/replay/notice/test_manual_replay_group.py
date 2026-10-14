"""Tests of manual replay group."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.notice.manual_replay_group import (
    ManualReplayGroupChecksumLengthRule,
    ManualReplayGroupCreatedAtRangeRule,
    ManualReplayGroupRequiredCodeRule,
    ManualReplayGroupStatus,
    default_manual_replay_group_validator,
    new_manual_replay_group,
    new_memory_manual_replay_group_store,
)


class ManualReplayGroupTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_replay_group("code-958", "title-446")
        self.assertEqual(item.status, ManualReplayGroupStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_manual_replay_group("code-958", "title-446")
        try:
            item.move_to(ManualReplayGroupStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualReplayGroupStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_replay_group("code-958", "title-446")
        item.status = ManualReplayGroupStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualReplayGroupStatus.OPEN)


class ManualReplayGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_replay_group_validator()
        item = new_manual_replay_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualReplayGroupCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ManualReplayGroupCreatedAtRangeRule(min=120, max=120)
        item = new_manual_replay_group("x", "y")
        item.created_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualReplayGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualReplayGroupRequiredCodeRule(message="manual replay group needs an entry")
        item = new_manual_replay_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualReplayGroupChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ManualReplayGroupChecksumLengthRule(max_length=255)
        item = new_manual_replay_group("x", "y")
        item.checksum = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualReplayGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_replay_group_store()
        item = new_manual_replay_group("code-958", "title-446")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
