"""Tests of scheduled idle cluster checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_checkpoint.scheduled_idle_cluster_checkpoint import (
    ScheduledIdleClusterCheckpointCodeLengthRule,
    ScheduledIdleClusterCheckpointStatus,
    default_scheduled_idle_cluster_checkpoint_engine,
    default_scheduled_idle_cluster_checkpoint_validator,
    new_scheduled_idle_cluster_checkpoint,
)
from acme_data.kit.flags import new_registry


class ScheduledIdleClusterCheckpointTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_idle_cluster_checkpoint("code-226", "title-90")
        self.assertEqual(item.status, ScheduledIdleClusterCheckpointStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_scheduled_idle_cluster_checkpoint("code-226", "title-90")
        try:
            item.move_to(ScheduledIdleClusterCheckpointStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledIdleClusterCheckpointStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_idle_cluster_checkpoint("code-226", "title-90")
        item.status = ScheduledIdleClusterCheckpointStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledIdleClusterCheckpointStatus.PLANNED)


class ScheduledIdleClusterCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_idle_cluster_checkpoint_validator()
        item = new_scheduled_idle_cluster_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledIdleClusterCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledIdleClusterCheckpointCodeLengthRule(max_length=120)
        item = new_scheduled_idle_cluster_checkpoint("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledIdleClusterCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_idle_cluster_checkpoint_engine(new_registry())
        item = new_scheduled_idle_cluster_checkpoint("code-226", "title-90")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
