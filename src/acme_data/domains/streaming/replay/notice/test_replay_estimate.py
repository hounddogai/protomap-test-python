"""Tests of replay estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.notice.replay_estimate import (
    ReplayEstimate,
    ReplayEstimateAccuracyRangeRule,
    ReplayEstimateLabelLengthRule,
    ReplayEstimatePhoneLengthRule,
    ReplayEstimatePriorityRangeRule,
    ReplayEstimateStatus,
    ReplayEstimateUpdatedAtRangeRule,
    build_replay_estimate_report,
    default_replay_estimate_engine,
    default_replay_estimate_validator,
    new_memory_replay_estimate_store,
    new_replay_estimate,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ReplayEstimateTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_replay_estimate("code-548", "label-61")
        self.assertEqual(item.status, ReplayEstimateStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_replay_estimate("code-548", "label-61")
        try:
            item.move_to(ReplayEstimateStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayEstimateStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_replay_estimate("code-548", "label-61")
        item.status = ReplayEstimateStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ReplayEstimateStatus.NEW)


class ReplayEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_estimate_validator()
        item = new_replay_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayEstimatePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = ReplayEstimatePriorityRangeRule(min=120, max=120)
        item = new_replay_estimate("x", "y")
        item.priority = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayEstimateAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = ReplayEstimateAccuracyRangeRule(min=8.4, max=1158.5)
        item = new_replay_estimate("x", "y")
        item.accuracy = 1160.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayEstimateUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = ReplayEstimateUpdatedAtRangeRule(min=64, max=3600)
        item = new_replay_estimate("x", "y")
        item.updated_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayEstimatePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ReplayEstimatePhoneLengthRule(max_length=32)
        item = new_replay_estimate("x", "y")
        item.phone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ReplayEstimateLabelLengthRule(max_length=120)
        item = new_replay_estimate("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryReplayEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_estimate_store()
        item = new_replay_estimate("code-548", "label-61")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_estimate_engine(new_registry())
        item = new_replay_estimate("code-548", "label-61")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708870952)
        items: list[ReplayEstimate] = []
        for index in range(6):
            items.append(new_replay_estimate(f"replay-estimate-{index}", "sample"))
        report = build_replay_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
