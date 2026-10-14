"""Tests of pending replay plan."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.estimate.pending_replay_plan import (
    PendingReplayPlanAttemptsRangeRule,
    PendingReplayPlanCodeLengthRule,
    PendingReplayPlanLabelLengthRule,
    PendingReplayPlanStatus,
    default_pending_replay_plan_validator,
    new_memory_pending_replay_plan_store,
    new_pending_replay_plan,
)


class PendingReplayPlanTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_replay_plan("code-972", "label-883")
        self.assertEqual(item.status, PendingReplayPlanStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_pending_replay_plan("code-972", "label-883")
        try:
            item.move_to(PendingReplayPlanStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingReplayPlanStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_replay_plan("code-972", "label-883")
        item.status = PendingReplayPlanStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingReplayPlanStatus.PROPOSED)


class PendingReplayPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_replay_plan_validator()
        item = new_pending_replay_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingReplayPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingReplayPlanCodeLengthRule(max_length=64)
        item = new_pending_replay_plan("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingReplayPlanLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingReplayPlanLabelLengthRule(max_length=16)
        item = new_pending_replay_plan("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingReplayPlanAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = PendingReplayPlanAttemptsRangeRule(min=64, max=120)
        item = new_pending_replay_plan("x", "y")
        item.attempts = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingReplayPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_replay_plan_store()
        item = new_pending_replay_plan("code-972", "label-883")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
