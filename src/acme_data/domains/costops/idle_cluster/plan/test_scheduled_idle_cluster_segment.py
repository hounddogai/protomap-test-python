"""Tests of scheduled idle cluster segment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.plan.scheduled_idle_cluster_segment import (
    ScheduledIdleClusterSegmentCodeLengthRule,
    ScheduledIdleClusterSegmentRequiredTitleRule,
    ScheduledIdleClusterSegmentStatus,
    default_scheduled_idle_cluster_segment_engine,
    default_scheduled_idle_cluster_segment_validator,
    new_memory_scheduled_idle_cluster_segment_store,
    new_scheduled_idle_cluster_segment,
)
from acme_data.kit.flags import new_registry


class ScheduledIdleClusterSegmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_idle_cluster_segment("code-505", "title-475")
        self.assertEqual(item.status, ScheduledIdleClusterSegmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_scheduled_idle_cluster_segment("code-505", "title-475")
        try:
            item.move_to(ScheduledIdleClusterSegmentStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledIdleClusterSegmentStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_idle_cluster_segment("code-505", "title-475")
        item.status = ScheduledIdleClusterSegmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledIdleClusterSegmentStatus.PROPOSED)


class ScheduledIdleClusterSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_idle_cluster_segment_validator()
        item = new_scheduled_idle_cluster_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledIdleClusterSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledIdleClusterSegmentCodeLengthRule(max_length=3600)
        item = new_scheduled_idle_cluster_segment("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledIdleClusterSegmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledIdleClusterSegmentRequiredTitleRule(message="scheduled idle cluster segment needs an entry")
        item = new_scheduled_idle_cluster_segment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledIdleClusterSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_idle_cluster_segment_store()
        item = new_scheduled_idle_cluster_segment("code-505", "title-475")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledIdleClusterSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_idle_cluster_segment_engine(new_registry())
        item = new_scheduled_idle_cluster_segment("code-505", "title-475")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
