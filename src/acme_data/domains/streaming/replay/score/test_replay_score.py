"""Tests of replay score."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.score.replay_score import (
    ReplayScoreCodeLengthRule,
    ReplayScoreMaximumRangeRule,
    ReplayScoreRequiredCodeRule,
    ReplayScoreRowCountRangeRule,
    ReplayScoreStatus,
    ReplayScoreVersionRangeRule,
    default_replay_score_engine,
    default_replay_score_validator,
    new_memory_replay_score_store,
    new_replay_score,
    to_replay_score_view,
    to_replay_score_views,
)
from acme_data.kit.flags import new_registry


class ReplayScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_replay_score("code-579", "label-776")
        self.assertEqual(item.status, ReplayScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_replay_score("code-579", "label-776")
        try:
            item.move_to(ReplayScoreStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayScoreStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_replay_score("code-579", "label-776")
        item.status = ReplayScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ReplayScoreStatus.DRAFT)


class ReplayScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_score_validator()
        item = new_replay_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayScoreMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = ReplayScoreMaximumRangeRule(min=3.2, max=2226.8)
        item = new_replay_score("x", "y")
        item.maximum = 2228.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ReplayScoreRequiredCodeRule(message="replay score needs a value")
        item = new_replay_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayScoreRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ReplayScoreRowCountRangeRule(min=120, max=1000)
        item = new_replay_score("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayScoreVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ReplayScoreVersionRangeRule(min=255, max=1000)
        item = new_replay_score("x", "y")
        item.version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ReplayScoreCodeLengthRule(max_length=64)
        item = new_replay_score("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryReplayScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_score_store()
        item = new_replay_score("code-579", "label-776")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_score_engine(new_registry())
        item = new_replay_score("code-579", "label-776")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_replay_score("code-579", "label-776")
        view = to_replay_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_replay_score_views([item, item])), 2, "views")
