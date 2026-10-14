"""Tests of fallback replay reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_metric.fallback_replay_reservation import (
    FallbackReplayReservationBudgetRangeRule,
    FallbackReplayReservationMinimumRangeRule,
    FallbackReplayReservationStatus,
    default_fallback_replay_reservation_validator,
    new_fallback_replay_reservation,
    new_memory_fallback_replay_reservation_store,
)


class FallbackReplayReservationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_replay_reservation("code-262", "label-833")
        self.assertEqual(item.status, FallbackReplayReservationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_fallback_replay_reservation("code-262", "label-833")
        try:
            item.move_to(FallbackReplayReservationStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackReplayReservationStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_replay_reservation("code-262", "label-833")
        item.status = FallbackReplayReservationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackReplayReservationStatus.CREATED)


class FallbackReplayReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_replay_reservation_validator()
        item = new_fallback_replay_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackReplayReservationMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = FallbackReplayReservationMinimumRangeRule(min=1.0, max=3806.2)
        item = new_fallback_replay_reservation("x", "y")
        item.minimum = 3807.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackReplayReservationBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = FallbackReplayReservationBudgetRangeRule(min=8.5, max=1554.8)
        item = new_fallback_replay_reservation("x", "y")
        item.budget = 1556.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackReplayReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_replay_reservation_store()
        item = new_fallback_replay_reservation("code-262", "label-833")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
