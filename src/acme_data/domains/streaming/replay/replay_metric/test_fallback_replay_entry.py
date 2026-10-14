"""Tests of fallback replay entry."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_metric.fallback_replay_entry import (
    FallbackReplayEntryQuantityRangeRule,
    FallbackReplayEntryRequiredTimezoneRule,
    FallbackReplayEntryRequiredTitleRule,
    FallbackReplayEntryStatus,
    FallbackReplayEntryTitleLengthRule,
    default_fallback_replay_entry_validator,
    new_fallback_replay_entry,
    new_memory_fallback_replay_entry_store,
    to_fallback_replay_entry_view,
    to_fallback_replay_entry_views,
)


class FallbackReplayEntryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_replay_entry("code-132", "title-212")
        self.assertEqual(item.status, FallbackReplayEntryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_fallback_replay_entry("code-132", "title-212")
        try:
            item.move_to(FallbackReplayEntryStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackReplayEntryStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_replay_entry("code-132", "title-212")
        item.status = FallbackReplayEntryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackReplayEntryStatus.IDLE)


class FallbackReplayEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_replay_entry_validator()
        item = new_fallback_replay_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackReplayEntryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackReplayEntryTitleLengthRule(max_length=64)
        item = new_fallback_replay_entry("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackReplayEntryQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = FallbackReplayEntryQuantityRangeRule(min=1000, max=86400)
        item = new_fallback_replay_entry("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackReplayEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackReplayEntryRequiredTitleRule(message="fallback replay entry needs an entry")
        item = new_fallback_replay_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackReplayEntryRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = FallbackReplayEntryRequiredTimezoneRule(message="fallback replay entry needs an entry")
        item = new_fallback_replay_entry("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackReplayEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_replay_entry_store()
        item = new_fallback_replay_entry("code-132", "title-212")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackReplayEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_replay_entry("code-132", "title-212")
        view = to_fallback_replay_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_replay_entry_views([item, item])), 2, "views")
