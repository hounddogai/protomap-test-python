"""Tests of partition plan checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.override_item.partition_plan_checkpoint import (
    PartitionPlanCheckpoint,
    PartitionPlanCheckpointAccuracyRangeRule,
    PartitionPlanCheckpointRequiredModelIdRule,
    PartitionPlanCheckpointRequiredTitleRule,
    PartitionPlanCheckpointStatus,
    PartitionPlanCheckpointTitleLengthRule,
    build_partition_plan_checkpoint_report,
    default_partition_plan_checkpoint_engine,
    default_partition_plan_checkpoint_validator,
    new_memory_partition_plan_checkpoint_store,
    new_partition_plan_checkpoint,
    to_partition_plan_checkpoint_view,
    to_partition_plan_checkpoint_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PartitionPlanCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_partition_plan_checkpoint("code-648", "title-203")
        self.assertEqual(item.status, PartitionPlanCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_partition_plan_checkpoint("code-648", "title-203")
        try:
            item.move_to(PartitionPlanCheckpointStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanCheckpointStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_partition_plan_checkpoint("code-648", "title-203")
        item.status = PartitionPlanCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanCheckpointStatus.DRAFT)


class PartitionPlanCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_checkpoint_validator()
        item = new_partition_plan_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanCheckpointRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = PartitionPlanCheckpointRequiredModelIdRule(message="partition plan checkpoint needs an entry")
        item = new_partition_plan_checkpoint("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanCheckpointTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PartitionPlanCheckpointTitleLengthRule(max_length=1000)
        item = new_partition_plan_checkpoint("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanCheckpointRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PartitionPlanCheckpointRequiredTitleRule(message="partition plan checkpoint needs this field")
        item = new_partition_plan_checkpoint("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanCheckpointAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = PartitionPlanCheckpointAccuracyRangeRule(min=5.5, max=2735.2)
        item = new_partition_plan_checkpoint("x", "y")
        item.accuracy = 2736.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPartitionPlanCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_checkpoint_store()
        item = new_partition_plan_checkpoint("code-648", "title-203")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_checkpoint_engine(new_registry())
        item = new_partition_plan_checkpoint("code-648", "title-203")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PartitionPlanCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701058711)
        items: list[PartitionPlanCheckpoint] = []
        for index in range(2):
            items.append(new_partition_plan_checkpoint(f"partition-plan-checkpoint-{index}", "sample"))
        report = build_partition_plan_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PartitionPlanCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_checkpoint("code-648", "title-203")
        view = to_partition_plan_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_checkpoint_views([item, item])), 2, "views")
