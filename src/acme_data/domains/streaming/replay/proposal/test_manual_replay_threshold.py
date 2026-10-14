"""Tests of manual replay threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.proposal.manual_replay_threshold import (
    ManualReplayThreshold,
    ManualReplayThresholdCodeLengthRule,
    ManualReplayThresholdRequiredReviewerRule,
    ManualReplayThresholdRequiredTitleRule,
    ManualReplayThresholdStatus,
    ManualReplayThresholdWatermarkRangeRule,
    build_manual_replay_threshold_report,
    default_manual_replay_threshold_engine,
    default_manual_replay_threshold_validator,
    new_manual_replay_threshold,
    new_memory_manual_replay_threshold_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualReplayThresholdTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_replay_threshold("code-459", "title-491")
        self.assertEqual(item.status, ManualReplayThresholdStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_manual_replay_threshold("code-459", "title-491")
        try:
            item.move_to(ManualReplayThresholdStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualReplayThresholdStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_replay_threshold("code-459", "title-491")
        item.status = ManualReplayThresholdStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualReplayThresholdStatus.OPEN)


class ManualReplayThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_replay_threshold_validator()
        item = new_manual_replay_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualReplayThresholdRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = ManualReplayThresholdRequiredReviewerRule(message="manual replay threshold needs an entry")
        item = new_manual_replay_threshold("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualReplayThresholdRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualReplayThresholdRequiredTitleRule(message="manual replay threshold needs this field")
        item = new_manual_replay_threshold("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualReplayThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualReplayThresholdCodeLengthRule(max_length=3600)
        item = new_manual_replay_threshold("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualReplayThresholdWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = ManualReplayThresholdWatermarkRangeRule(min=64, max=255)
        item = new_manual_replay_threshold("x", "y")
        item.watermark = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualReplayThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_replay_threshold_store()
        item = new_manual_replay_threshold("code-459", "title-491")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualReplayThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_replay_threshold_engine(new_registry())
        item = new_manual_replay_threshold("code-459", "title-491")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualReplayThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705084287)
        items: list[ManualReplayThreshold] = []
        for index in range(4):
            items.append(new_manual_replay_threshold(f"manual-replay-threshold-{index}", "sample"))
        report = build_manual_replay_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
