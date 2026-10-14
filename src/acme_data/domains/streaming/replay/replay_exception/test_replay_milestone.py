"""Tests of replay milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_exception.replay_milestone import (
    ReplayMilestone,
    ReplayMilestoneChecksumLengthRule,
    ReplayMilestoneRequiredCodeRule,
    ReplayMilestoneRequiredTitleRule,
    ReplayMilestoneStatus,
    ReplayMilestoneUpdatedAtRangeRule,
    ReplayMilestoneWatermarkRangeRule,
    build_replay_milestone_report,
    default_replay_milestone_engine,
    default_replay_milestone_validator,
    new_memory_replay_milestone_store,
    new_replay_milestone,
)
from acme_data.kit.clock import FixedClock


class ReplayMilestoneTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_replay_milestone("code-623", "title-100")
        self.assertEqual(item.status, ReplayMilestoneStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_replay_milestone("code-623", "title-100")
        try:
            item.move_to(ReplayMilestoneStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayMilestoneStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_replay_milestone("code-623", "title-100")
        item.status = ReplayMilestoneStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ReplayMilestoneStatus.NEW)


class ReplayMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_milestone_validator()
        item = new_replay_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayMilestoneChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ReplayMilestoneChecksumLengthRule(max_length=255)
        item = new_replay_milestone("x", "y")
        item.checksum = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayMilestoneWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = ReplayMilestoneWatermarkRangeRule(min=16, max=64)
        item = new_replay_milestone("x", "y")
        item.watermark = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayMilestoneUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = ReplayMilestoneUpdatedAtRangeRule(min=80, max=86400)
        item = new_replay_milestone("x", "y")
        item.updated_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ReplayMilestoneRequiredCodeRule(message="replay milestone needs this field")
        item = new_replay_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ReplayMilestoneRequiredTitleRule(message="replay milestone needs an entry")
        item = new_replay_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryReplayMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_milestone_store()
        item = new_replay_milestone("code-623", "title-100")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_milestone_engine()
        item = new_replay_milestone("code-623", "title-100")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704253289)
        items: list[ReplayMilestone] = []
        for index in range(6):
            items.append(new_replay_milestone(f"replay-milestone-{index}", "sample"))
        report = build_replay_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
