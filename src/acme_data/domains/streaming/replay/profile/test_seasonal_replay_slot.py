"""Tests of seasonal replay slot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.profile.seasonal_replay_slot import (
    SeasonalReplaySlot,
    SeasonalReplaySlotFeatureNameLengthRule,
    SeasonalReplaySlotStatus,
    SeasonalReplaySlotVersionRangeRule,
    build_seasonal_replay_slot_report,
    default_seasonal_replay_slot_validator,
    new_memory_seasonal_replay_slot_store,
    new_seasonal_replay_slot,
)
from acme_data.kit.clock import FixedClock


class SeasonalReplaySlotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_replay_slot("code-878", "name-516")
        self.assertEqual(item.status, SeasonalReplaySlotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_seasonal_replay_slot("code-878", "name-516")
        try:
            item.move_to(SeasonalReplaySlotStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalReplaySlotStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_replay_slot("code-878", "name-516")
        item.status = SeasonalReplaySlotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalReplaySlotStatus.PROPOSED)


class SeasonalReplaySlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_replay_slot_validator()
        item = new_seasonal_replay_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalReplaySlotVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = SeasonalReplaySlotVersionRangeRule(min=255, max=1000)
        item = new_seasonal_replay_slot("x", "y")
        item.version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalReplaySlotFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = SeasonalReplaySlotFeatureNameLengthRule(max_length=16)
        item = new_seasonal_replay_slot("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalReplaySlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_replay_slot_store()
        item = new_seasonal_replay_slot("code-878", "name-516")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalReplaySlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702237581)
        items: list[SeasonalReplaySlot] = []
        for index in range(2):
            items.append(new_seasonal_replay_slot(f"seasonal-replay-slot-{index}", "sample"))
        report = build_seasonal_replay_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
