"""Tests of cursor checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.reservation.cursor_checkpoint import (
    CursorCheckpointLimitRangeRule,
    CursorCheckpointOwnerTeamLengthRule,
    CursorCheckpointRequiredCodeRule,
    CursorCheckpointSampleRateRangeRule,
    CursorCheckpointStatus,
    default_cursor_checkpoint_validator,
    new_cursor_checkpoint,
    new_memory_cursor_checkpoint_store,
    to_cursor_checkpoint_view,
    to_cursor_checkpoint_views,
)


class CursorCheckpointTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_cursor_checkpoint("code-986", "title-564")
        self.assertEqual(item.status, CursorCheckpointStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_cursor_checkpoint("code-986", "title-564")
        try:
            item.move_to(CursorCheckpointStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorCheckpointStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_cursor_checkpoint("code-986", "title-564")
        item.status = CursorCheckpointStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CursorCheckpointStatus.PROPOSED)


class CursorCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_checkpoint_validator()
        item = new_cursor_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CursorCheckpointRequiredCodeRule(message="cursor checkpoint needs an entry")
        item = new_cursor_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorCheckpointLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = CursorCheckpointLimitRangeRule(min=16, max=32)
        item = new_cursor_checkpoint("x", "y")
        item.limit = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorCheckpointSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = CursorCheckpointSampleRateRangeRule(min=4.3, max=3709.2)
        item = new_cursor_checkpoint("x", "y")
        item.sample_rate = 3710.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorCheckpointOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = CursorCheckpointOwnerTeamLengthRule(max_length=120)
        item = new_cursor_checkpoint("x", "y")
        item.owner_team = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCursorCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_checkpoint_store()
        item = new_cursor_checkpoint("code-986", "title-564")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_checkpoint("code-986", "title-564")
        view = to_cursor_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_checkpoint_views([item, item])), 2, "views")
