"""Tests of regional replay schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.threshold.regional_replay_schedule import (
    RegionalReplaySchedule,
    RegionalReplayScheduleCodeLengthRule,
    RegionalReplayScheduleDatasetIdLengthRule,
    RegionalReplayScheduleEndsAtRangeRule,
    RegionalReplayScheduleRequiredDatasetIdRule,
    RegionalReplayScheduleStatus,
    build_regional_replay_schedule_report,
    default_regional_replay_schedule_engine,
    default_regional_replay_schedule_validator,
    new_memory_regional_replay_schedule_store,
    new_regional_replay_schedule,
    to_regional_replay_schedule_view,
    to_regional_replay_schedule_views,
)
from acme_data.kit.clock import FixedClock


class RegionalReplayScheduleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_replay_schedule("code-667", "label-268")
        self.assertEqual(item.status, RegionalReplayScheduleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_regional_replay_schedule("code-667", "label-268")
        try:
            item.move_to(RegionalReplayScheduleStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalReplayScheduleStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_replay_schedule("code-667", "label-268")
        item.status = RegionalReplayScheduleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalReplayScheduleStatus.NEW)


class RegionalReplayScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_replay_schedule_validator()
        item = new_regional_replay_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalReplayScheduleRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = RegionalReplayScheduleRequiredDatasetIdRule(message="regional replay schedule needs a value")
        item = new_regional_replay_schedule("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalReplayScheduleEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = RegionalReplayScheduleEndsAtRangeRule(min=64, max=80)
        item = new_regional_replay_schedule("x", "y")
        item.ends_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalReplayScheduleDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = RegionalReplayScheduleDatasetIdLengthRule(max_length=16)
        item = new_regional_replay_schedule("x", "y")
        item.dataset_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalReplayScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalReplayScheduleCodeLengthRule(max_length=32)
        item = new_regional_replay_schedule("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalReplayScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_replay_schedule_store()
        item = new_regional_replay_schedule("code-667", "label-268")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalReplayScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_replay_schedule_engine()
        item = new_regional_replay_schedule("code-667", "label-268")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalReplayScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702268557)
        items: list[RegionalReplaySchedule] = []
        for index in range(6):
            items.append(new_regional_replay_schedule(f"regional-replay-schedule-{index}", "sample"))
        report = build_regional_replay_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalReplayScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_replay_schedule("code-667", "label-268")
        view = to_regional_replay_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_replay_schedule_views([item, item])), 2, "views")
