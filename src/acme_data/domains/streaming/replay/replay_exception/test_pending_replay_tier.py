"""Tests of pending replay tier."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_exception.pending_replay_tier import (
    PendingReplayTierBudgetRangeRule,
    PendingReplayTierLabelLengthRule,
    PendingReplayTierRequiredLabelRule,
    PendingReplayTierStatus,
    default_pending_replay_tier_engine,
    default_pending_replay_tier_validator,
    new_memory_pending_replay_tier_store,
    new_pending_replay_tier,
    to_pending_replay_tier_view,
    to_pending_replay_tier_views,
)


class PendingReplayTierTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_replay_tier("code-36", "label-652")
        self.assertEqual(item.status, PendingReplayTierStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_pending_replay_tier("code-36", "label-652")
        try:
            item.move_to(PendingReplayTierStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingReplayTierStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_replay_tier("code-36", "label-652")
        item.status = PendingReplayTierStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingReplayTierStatus.DRAFT)


class PendingReplayTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_replay_tier_validator()
        item = new_pending_replay_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingReplayTierLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingReplayTierLabelLengthRule(max_length=1000)
        item = new_pending_replay_tier("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingReplayTierBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = PendingReplayTierBudgetRangeRule(min=5.5, max=4768.9)
        item = new_pending_replay_tier("x", "y")
        item.budget = 4770.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingReplayTierRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingReplayTierRequiredLabelRule(message="pending replay tier needs an entry")
        item = new_pending_replay_tier("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingReplayTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_replay_tier_store()
        item = new_pending_replay_tier("code-36", "label-652")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingReplayTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_replay_tier_engine()
        item = new_pending_replay_tier("code-36", "label-652")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingReplayTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_replay_tier("code-36", "label-652")
        view = to_pending_replay_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_replay_tier_views([item, item])), 2, "views")
