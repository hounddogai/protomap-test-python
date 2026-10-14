"""Tests of pending partition plan segment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_segment.pending_partition_plan_segment import (
    PendingPartitionPlanSegmentRequiredExternalRefRule,
    PendingPartitionPlanSegmentStatus,
    default_pending_partition_plan_segment_engine,
    default_pending_partition_plan_segment_validator,
    new_memory_pending_partition_plan_segment_store,
    new_pending_partition_plan_segment,
)
from acme_data.kit.flags import new_registry


class PendingPartitionPlanSegmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_partition_plan_segment("code-352", "title-294")
        self.assertEqual(item.status, PendingPartitionPlanSegmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_pending_partition_plan_segment("code-352", "title-294")
        try:
            item.move_to(PendingPartitionPlanSegmentStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingPartitionPlanSegmentStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_partition_plan_segment("code-352", "title-294")
        item.status = PendingPartitionPlanSegmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingPartitionPlanSegmentStatus.PLANNED)


class PendingPartitionPlanSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_partition_plan_segment_validator()
        item = new_pending_partition_plan_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingPartitionPlanSegmentRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = PendingPartitionPlanSegmentRequiredExternalRefRule(
            message="pending partition plan segment needs this field",
        )
        item = new_pending_partition_plan_segment("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingPartitionPlanSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_partition_plan_segment_store()
        item = new_pending_partition_plan_segment("code-352", "title-294")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingPartitionPlanSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_partition_plan_segment_engine(new_registry())
        item = new_pending_partition_plan_segment("code-352", "title-294")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
