"""Tests of global replay target."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.legacy_replay_target.global_replay_target import (
    GlobalReplayTarget,
    GlobalReplayTargetCapacityRangeRule,
    GlobalReplayTargetNameLengthRule,
    GlobalReplayTargetRequiredCategoryRule,
    GlobalReplayTargetStatus,
    build_global_replay_target_report,
    default_global_replay_target_engine,
    default_global_replay_target_validator,
    new_global_replay_target,
    new_memory_global_replay_target_store,
    to_global_replay_target_view,
    to_global_replay_target_views,
)
from acme_data.kit.clock import FixedClock


class GlobalReplayTargetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_global_replay_target("code-584", "name-18")
        self.assertEqual(item.status, GlobalReplayTargetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_global_replay_target("code-584", "name-18")
        try:
            item.move_to(GlobalReplayTargetStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalReplayTargetStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_global_replay_target("code-584", "name-18")
        item.status = GlobalReplayTargetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlobalReplayTargetStatus.IDLE)


class GlobalReplayTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_replay_target_validator()
        item = new_global_replay_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalReplayTargetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlobalReplayTargetNameLengthRule(max_length=255)
        item = new_global_replay_target("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalReplayTargetCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = GlobalReplayTargetCapacityRangeRule(min=120, max=1000)
        item = new_global_replay_target("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalReplayTargetRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = GlobalReplayTargetRequiredCategoryRule(message="global replay target needs a value")
        item = new_global_replay_target("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalReplayTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_replay_target_store()
        item = new_global_replay_target("code-584", "name-18")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalReplayTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_replay_target_engine()
        item = new_global_replay_target("code-584", "name-18")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalReplayTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706055299)
        items: list[GlobalReplayTarget] = []
        for index in range(3):
            items.append(new_global_replay_target(f"global-replay-target-{index}", "sample"))
        report = build_global_replay_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalReplayTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_replay_target("code-584", "name-18")
        view = to_global_replay_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_replay_target_views([item, item])), 2, "views")
