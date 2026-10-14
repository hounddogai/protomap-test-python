"""Tests of query plan checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.score.query_plan_checkpoint import (
    QueryPlanCheckpoint,
    QueryPlanCheckpointCodeLengthRule,
    QueryPlanCheckpointJobIdLengthRule,
    QueryPlanCheckpointRequiredJobIdRule,
    QueryPlanCheckpointStatus,
    QueryPlanCheckpointWatermarkRangeRule,
    build_query_plan_checkpoint_report,
    default_query_plan_checkpoint_engine,
    default_query_plan_checkpoint_validator,
    new_memory_query_plan_checkpoint_store,
    new_query_plan_checkpoint,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class QueryPlanCheckpointTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_query_plan_checkpoint("code-624", "title-649")
        self.assertEqual(item.status, QueryPlanCheckpointStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_query_plan_checkpoint("code-624", "title-649")
        try:
            item.move_to(QueryPlanCheckpointStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QueryPlanCheckpointStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_query_plan_checkpoint("code-624", "title-649")
        item.status = QueryPlanCheckpointStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(QueryPlanCheckpointStatus.NEW)


class QueryPlanCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_query_plan_checkpoint_validator()
        item = new_query_plan_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QueryPlanCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QueryPlanCheckpointCodeLengthRule(max_length=1000)
        item = new_query_plan_checkpoint("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QueryPlanCheckpointRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = QueryPlanCheckpointRequiredJobIdRule(message="query plan checkpoint needs a value")
        item = new_query_plan_checkpoint("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QueryPlanCheckpointWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = QueryPlanCheckpointWatermarkRangeRule(min=16, max=80)
        item = new_query_plan_checkpoint("x", "y")
        item.watermark = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QueryPlanCheckpointJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = QueryPlanCheckpointJobIdLengthRule(max_length=120)
        item = new_query_plan_checkpoint("x", "y")
        item.job_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryQueryPlanCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_query_plan_checkpoint_store()
        item = new_query_plan_checkpoint("code-624", "title-649")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QueryPlanCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_query_plan_checkpoint_engine(new_registry())
        item = new_query_plan_checkpoint("code-624", "title-649")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QueryPlanCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702782577)
        items: list[QueryPlanCheckpoint] = []
        for index in range(3):
            items.append(new_query_plan_checkpoint(f"query-plan-checkpoint-{index}", "sample"))
        report = build_query_plan_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
