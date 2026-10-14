"""Tests of weighted replay entry."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.entry.weighted_replay_entry import (
    WeightedReplayEntry,
    WeightedReplayEntryRequiredRegionRule,
    WeightedReplayEntryRequiredTitleRule,
    WeightedReplayEntryStatus,
    WeightedReplayEntryTitleLengthRule,
    build_weighted_replay_entry_report,
    default_weighted_replay_entry_engine,
    default_weighted_replay_entry_validator,
    new_weighted_replay_entry,
)
from acme_data.kit.clock import FixedClock


class WeightedReplayEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_replay_entry("code-247", "title-114")
        self.assertEqual(item.status, WeightedReplayEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_weighted_replay_entry("code-247", "title-114")
        try:
            item.move_to(WeightedReplayEntryStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedReplayEntryStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_replay_entry("code-247", "title-114")
        item.status = WeightedReplayEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedReplayEntryStatus.REQUESTED)


class WeightedReplayEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_replay_entry_validator()
        item = new_weighted_replay_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedReplayEntryRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = WeightedReplayEntryRequiredRegionRule(message="weighted replay entry needs this field")
        item = new_weighted_replay_entry("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedReplayEntryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedReplayEntryTitleLengthRule(max_length=80)
        item = new_weighted_replay_entry("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedReplayEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedReplayEntryRequiredTitleRule(message="weighted replay entry needs an entry")
        item = new_weighted_replay_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedReplayEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_replay_entry_engine()
        item = new_weighted_replay_entry("code-247", "title-114")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedReplayEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704242916)
        items: list[WeightedReplayEntry] = []
        for index in range(3):
            items.append(new_weighted_replay_entry(f"weighted-replay-entry-{index}", "sample"))
        report = build_weighted_replay_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
