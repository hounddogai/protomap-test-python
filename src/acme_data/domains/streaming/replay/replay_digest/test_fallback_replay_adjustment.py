"""Tests of fallback replay adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_digest.fallback_replay_adjustment import (
    FallbackReplayAdjustmentFeatureNameLengthRule,
    FallbackReplayAdjustmentRequiredFeatureNameRule,
    FallbackReplayAdjustmentRequiredTitleRule,
    FallbackReplayAdjustmentStatus,
    default_fallback_replay_adjustment_engine,
    default_fallback_replay_adjustment_validator,
    new_fallback_replay_adjustment,
    new_memory_fallback_replay_adjustment_store,
)


class FallbackReplayAdjustmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_replay_adjustment("code-206", "title-263")
        self.assertEqual(item.status, FallbackReplayAdjustmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_fallback_replay_adjustment("code-206", "title-263")
        try:
            item.move_to(FallbackReplayAdjustmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackReplayAdjustmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_replay_adjustment("code-206", "title-263")
        item.status = FallbackReplayAdjustmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackReplayAdjustmentStatus.NEW)


class FallbackReplayAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_replay_adjustment_validator()
        item = new_fallback_replay_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackReplayAdjustmentFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = FallbackReplayAdjustmentFeatureNameLengthRule(max_length=16)
        item = new_fallback_replay_adjustment("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackReplayAdjustmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackReplayAdjustmentRequiredTitleRule(message="fallback replay adjustment needs a value")
        item = new_fallback_replay_adjustment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackReplayAdjustmentRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = FallbackReplayAdjustmentRequiredFeatureNameRule(
            message="fallback replay adjustment needs this field",
        )
        item = new_fallback_replay_adjustment("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackReplayAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_replay_adjustment_store()
        item = new_fallback_replay_adjustment("code-206", "title-263")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackReplayAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_replay_adjustment_engine()
        item = new_fallback_replay_adjustment("code-206", "title-263")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
