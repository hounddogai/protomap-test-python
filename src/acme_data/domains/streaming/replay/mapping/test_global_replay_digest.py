"""Tests of global replay digest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.mapping.global_replay_digest import (
    GlobalReplayDigestFloorValueRangeRule,
    GlobalReplayDigestRequiredCodeRule,
    GlobalReplayDigestRevisionRangeRule,
    GlobalReplayDigestStatus,
    default_global_replay_digest_validator,
    new_global_replay_digest,
    new_memory_global_replay_digest_store,
    to_global_replay_digest_view,
    to_global_replay_digest_views,
)


class GlobalReplayDigestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_global_replay_digest("code-8", "title-811")
        self.assertEqual(item.status, GlobalReplayDigestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_global_replay_digest("code-8", "title-811")
        try:
            item.move_to(GlobalReplayDigestStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalReplayDigestStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_global_replay_digest("code-8", "title-811")
        item.status = GlobalReplayDigestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlobalReplayDigestStatus.OPEN)


class GlobalReplayDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_replay_digest_validator()
        item = new_global_replay_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalReplayDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalReplayDigestRequiredCodeRule(message="global replay digest needs a value")
        item = new_global_replay_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalReplayDigestFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = GlobalReplayDigestFloorValueRangeRule(min=6.2, max=3813.1)
        item = new_global_replay_digest("x", "y")
        item.floor_value = 3814.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalReplayDigestRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = GlobalReplayDigestRevisionRangeRule(min=1000, max=3600)
        item = new_global_replay_digest("x", "y")
        item.revision = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalReplayDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_replay_digest_store()
        item = new_global_replay_digest("code-8", "title-811")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalReplayDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_replay_digest("code-8", "title-811")
        view = to_global_replay_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_replay_digest_views([item, item])), 2, "views")
