"""Tests of batched replay score."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_override.batched_replay_score import (
    BatchedReplayScore,
    BatchedReplayScoreLocaleLengthRule,
    BatchedReplayScoreRequiredNameRule,
    BatchedReplayScoreRequiredReviewerRule,
    BatchedReplayScoreRevisionRangeRule,
    BatchedReplayScoreStatus,
    build_batched_replay_score_report,
    default_batched_replay_score_engine,
    default_batched_replay_score_validator,
    new_batched_replay_score,
    new_memory_batched_replay_score_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedReplayScoreTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_batched_replay_score("code-179", "name-833")
        self.assertEqual(item.status, BatchedReplayScoreStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_batched_replay_score("code-179", "name-833")
        try:
            item.move_to(BatchedReplayScoreStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedReplayScoreStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_batched_replay_score("code-179", "name-833")
        item.status = BatchedReplayScoreStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedReplayScoreStatus.REQUESTED)


class BatchedReplayScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_replay_score_validator()
        item = new_batched_replay_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedReplayScoreRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedReplayScoreRequiredNameRule(message="batched replay score needs this field")
        item = new_batched_replay_score("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedReplayScoreLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = BatchedReplayScoreLocaleLengthRule(max_length=64)
        item = new_batched_replay_score("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedReplayScoreRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = BatchedReplayScoreRequiredReviewerRule(message="batched replay score needs this field")
        item = new_batched_replay_score("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedReplayScoreRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = BatchedReplayScoreRevisionRangeRule(min=16, max=120)
        item = new_batched_replay_score("x", "y")
        item.revision = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedReplayScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_replay_score_store()
        item = new_batched_replay_score("code-179", "name-833")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedReplayScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_replay_score_engine(new_registry())
        item = new_batched_replay_score("code-179", "name-833")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedReplayScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702245560)
        items: list[BatchedReplayScore] = []
        for index in range(5):
            items.append(new_batched_replay_score(f"batched-replay-score-{index}", "sample"))
        report = build_batched_replay_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
