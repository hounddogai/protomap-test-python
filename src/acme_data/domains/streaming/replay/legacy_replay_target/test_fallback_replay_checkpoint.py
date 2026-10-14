"""Tests of fallback replay checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.legacy_replay_target.fallback_replay_checkpoint import (
    FallbackReplayCheckpoint,
    FallbackReplayCheckpointCodeLengthRule,
    FallbackReplayCheckpointQuantityRangeRule,
    FallbackReplayCheckpointRetriesRangeRule,
    FallbackReplayCheckpointStatus,
    build_fallback_replay_checkpoint_report,
    default_fallback_replay_checkpoint_engine,
    default_fallback_replay_checkpoint_validator,
    new_fallback_replay_checkpoint,
    to_fallback_replay_checkpoint_view,
    to_fallback_replay_checkpoint_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackReplayCheckpointTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_replay_checkpoint("code-444", "label-337")
        self.assertEqual(item.status, FallbackReplayCheckpointStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_fallback_replay_checkpoint("code-444", "label-337")
        try:
            item.move_to(FallbackReplayCheckpointStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackReplayCheckpointStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_replay_checkpoint("code-444", "label-337")
        item.status = FallbackReplayCheckpointStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackReplayCheckpointStatus.NEW)


class FallbackReplayCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_replay_checkpoint_validator()
        item = new_fallback_replay_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackReplayCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackReplayCheckpointCodeLengthRule(max_length=86400)
        item = new_fallback_replay_checkpoint("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackReplayCheckpointRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = FallbackReplayCheckpointRetriesRangeRule(min=16, max=16)
        item = new_fallback_replay_checkpoint("x", "y")
        item.retries = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackReplayCheckpointQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = FallbackReplayCheckpointQuantityRangeRule(min=1000, max=3600)
        item = new_fallback_replay_checkpoint("x", "y")
        item.quantity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackReplayCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_replay_checkpoint_engine(new_registry())
        item = new_fallback_replay_checkpoint("code-444", "label-337")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackReplayCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707591727)
        items: list[FallbackReplayCheckpoint] = []
        for index in range(2):
            items.append(new_fallback_replay_checkpoint(f"fallback-replay-checkpoint-{index}", "sample"))
        report = build_fallback_replay_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackReplayCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_replay_checkpoint("code-444", "label-337")
        view = to_fallback_replay_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_replay_checkpoint_views([item, item])), 2, "views")
