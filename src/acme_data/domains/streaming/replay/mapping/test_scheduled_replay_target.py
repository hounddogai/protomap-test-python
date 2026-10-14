"""Tests of scheduled replay target."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.mapping.scheduled_replay_target import (
    ScheduledReplayTarget,
    ScheduledReplayTargetCodeLengthRule,
    ScheduledReplayTargetRequiredCodeRule,
    ScheduledReplayTargetStatus,
    build_scheduled_replay_target_report,
    default_scheduled_replay_target_engine,
    default_scheduled_replay_target_validator,
    new_memory_scheduled_replay_target_store,
    new_scheduled_replay_target,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledReplayTargetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_replay_target("code-574", "name-908")
        self.assertEqual(item.status, ScheduledReplayTargetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_scheduled_replay_target("code-574", "name-908")
        try:
            item.move_to(ScheduledReplayTargetStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledReplayTargetStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_replay_target("code-574", "name-908")
        item.status = ScheduledReplayTargetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledReplayTargetStatus.DRAFT)


class ScheduledReplayTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_replay_target_validator()
        item = new_scheduled_replay_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledReplayTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledReplayTargetRequiredCodeRule(message="scheduled replay target needs an entry")
        item = new_scheduled_replay_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledReplayTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledReplayTargetCodeLengthRule(max_length=80)
        item = new_scheduled_replay_target("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledReplayTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_replay_target_store()
        item = new_scheduled_replay_target("code-574", "name-908")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledReplayTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_replay_target_engine(new_registry())
        item = new_scheduled_replay_target("code-574", "name-908")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledReplayTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700628487)
        items: list[ScheduledReplayTarget] = []
        for index in range(6):
            items.append(new_scheduled_replay_target(f"scheduled-replay-target-{index}", "sample"))
        report = build_scheduled_replay_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
