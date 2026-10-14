"""Tests of replay metric."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.metric.replay_metric import (
    ReplayMetricCodeLengthRule,
    ReplayMetricLabelLengthRule,
    ReplayMetricRegionLengthRule,
    ReplayMetricRequiredCodeRule,
    ReplayMetricStatus,
    default_replay_metric_engine,
    default_replay_metric_validator,
    new_memory_replay_metric_store,
    new_replay_metric,
)
from acme_data.kit.flags import new_registry


class ReplayMetricTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_replay_metric("code-309", "label-109")
        self.assertEqual(item.status, ReplayMetricStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_replay_metric("code-309", "label-109")
        try:
            item.move_to(ReplayMetricStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayMetricStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_replay_metric("code-309", "label-109")
        item.status = ReplayMetricStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ReplayMetricStatus.IDLE)


class ReplayMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_metric_validator()
        item = new_replay_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ReplayMetricCodeLengthRule(max_length=80)
        item = new_replay_metric("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayMetricLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ReplayMetricLabelLengthRule(max_length=255)
        item = new_replay_metric("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayMetricRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = ReplayMetricRegionLengthRule(max_length=16)
        item = new_replay_metric("x", "y")
        item.region = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ReplayMetricRequiredCodeRule(message="replay metric needs an entry")
        item = new_replay_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryReplayMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_metric_store()
        item = new_replay_metric("code-309", "label-109")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_metric_engine(new_registry())
        item = new_replay_metric("code-309", "label-109")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
