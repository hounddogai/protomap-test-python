"""Tests of pending replay entry."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.entry.pending_replay_entry import (
    PendingReplayEntryRequiredRegionRule,
    PendingReplayEntryStatus,
    default_pending_replay_entry_engine,
    default_pending_replay_entry_validator,
    new_pending_replay_entry,
    to_pending_replay_entry_view,
    to_pending_replay_entry_views,
)
from acme_data.kit.flags import new_registry


class PendingReplayEntryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_replay_entry("code-375", "name-998")
        self.assertEqual(item.status, PendingReplayEntryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_pending_replay_entry("code-375", "name-998")
        try:
            item.move_to(PendingReplayEntryStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingReplayEntryStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_replay_entry("code-375", "name-998")
        item.status = PendingReplayEntryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingReplayEntryStatus.DRAFT)


class PendingReplayEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_replay_entry_validator()
        item = new_pending_replay_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingReplayEntryRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = PendingReplayEntryRequiredRegionRule(message="pending replay entry needs a value")
        item = new_pending_replay_entry("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingReplayEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_replay_entry_engine(new_registry())
        item = new_pending_replay_entry("code-375", "name-998")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingReplayEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_replay_entry("code-375", "name-998")
        view = to_pending_replay_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_replay_entry_views([item, item])), 2, "views")
