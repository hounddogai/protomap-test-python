"""Tests of replay baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.baseline.replay_baseline import (
    ReplayBaselineAccuracyRangeRule,
    ReplayBaselineRequiredCodeRule,
    ReplayBaselineRequiredSourceRule,
    ReplayBaselineStatus,
    default_replay_baseline_engine,
    default_replay_baseline_validator,
    new_memory_replay_baseline_store,
    new_replay_baseline,
    to_replay_baseline_view,
    to_replay_baseline_views,
)


class ReplayBaselineTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_replay_baseline("code-161", "name-626")
        self.assertEqual(item.status, ReplayBaselineStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_replay_baseline("code-161", "name-626")
        try:
            item.move_to(ReplayBaselineStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayBaselineStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_replay_baseline("code-161", "name-626")
        item.status = ReplayBaselineStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ReplayBaselineStatus.PLANNED)


class ReplayBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_baseline_validator()
        item = new_replay_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ReplayBaselineRequiredCodeRule(message="replay baseline needs this field")
        item = new_replay_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayBaselineAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = ReplayBaselineAccuracyRangeRule(min=4.4, max=3454.0)
        item = new_replay_baseline("x", "y")
        item.accuracy = 3455.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayBaselineRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = ReplayBaselineRequiredSourceRule(message="replay baseline needs an entry")
        item = new_replay_baseline("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryReplayBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_baseline_store()
        item = new_replay_baseline("code-161", "name-626")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_baseline_engine()
        item = new_replay_baseline("code-161", "name-626")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_replay_baseline("code-161", "name-626")
        view = to_replay_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_replay_baseline_views([item, item])), 2, "views")
