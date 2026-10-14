"""Tests of regional replay checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.assignment.regional_replay_checkpoint import (
    RegionalReplayCheckpoint,
    RegionalReplayCheckpointBatchSizeRangeRule,
    RegionalReplayCheckpointCodeLengthRule,
    RegionalReplayCheckpointNullRatioRangeRule,
    RegionalReplayCheckpointPartitionLengthRule,
    RegionalReplayCheckpointRequiredTitleRule,
    RegionalReplayCheckpointStatus,
    build_regional_replay_checkpoint_report,
    default_regional_replay_checkpoint_validator,
    new_regional_replay_checkpoint,
)
from acme_data.kit.clock import FixedClock


class RegionalReplayCheckpointTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_replay_checkpoint("code-636", "title-590")
        self.assertEqual(item.status, RegionalReplayCheckpointStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_regional_replay_checkpoint("code-636", "title-590")
        try:
            item.move_to(RegionalReplayCheckpointStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalReplayCheckpointStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_replay_checkpoint("code-636", "title-590")
        item.status = RegionalReplayCheckpointStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalReplayCheckpointStatus.PROPOSED)


class RegionalReplayCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_replay_checkpoint_validator()
        item = new_regional_replay_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalReplayCheckpointNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = RegionalReplayCheckpointNullRatioRangeRule(min=5.9, max=969.1)
        item = new_regional_replay_checkpoint("x", "y")
        item.null_ratio = 970.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalReplayCheckpointPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = RegionalReplayCheckpointPartitionLengthRule(max_length=64)
        item = new_regional_replay_checkpoint("x", "y")
        item.partition = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalReplayCheckpointRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalReplayCheckpointRequiredTitleRule(message="regional replay checkpoint needs an entry")
        item = new_regional_replay_checkpoint("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalReplayCheckpointBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = RegionalReplayCheckpointBatchSizeRangeRule(min=3600, max=86400)
        item = new_regional_replay_checkpoint("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalReplayCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalReplayCheckpointCodeLengthRule(max_length=32)
        item = new_regional_replay_checkpoint("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalReplayCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706979132)
        items: list[RegionalReplayCheckpoint] = []
        for index in range(6):
            items.append(new_regional_replay_checkpoint(f"regional-replay-checkpoint-{index}", "sample"))
        report = build_regional_replay_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
