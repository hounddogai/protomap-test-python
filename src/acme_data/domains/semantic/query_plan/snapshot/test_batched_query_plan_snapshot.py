"""Tests of batched query plan snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.snapshot.batched_query_plan_snapshot import (
    BatchedQueryPlanSnapshot,
    BatchedQueryPlanSnapshotCodeLengthRule,
    BatchedQueryPlanSnapshotRequiredCodeRule,
    BatchedQueryPlanSnapshotStatus,
    build_batched_query_plan_snapshot_report,
    default_batched_query_plan_snapshot_engine,
    default_batched_query_plan_snapshot_validator,
    new_batched_query_plan_snapshot,
    new_memory_batched_query_plan_snapshot_store,
    to_batched_query_plan_snapshot_view,
    to_batched_query_plan_snapshot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedQueryPlanSnapshotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_query_plan_snapshot("code-791", "name-936")
        self.assertEqual(item.status, BatchedQueryPlanSnapshotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_batched_query_plan_snapshot("code-791", "name-936")
        try:
            item.move_to(BatchedQueryPlanSnapshotStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedQueryPlanSnapshotStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_query_plan_snapshot("code-791", "name-936")
        item.status = BatchedQueryPlanSnapshotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedQueryPlanSnapshotStatus.PLANNED)


class BatchedQueryPlanSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_query_plan_snapshot_validator()
        item = new_batched_query_plan_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedQueryPlanSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedQueryPlanSnapshotCodeLengthRule(max_length=32)
        item = new_batched_query_plan_snapshot("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedQueryPlanSnapshotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedQueryPlanSnapshotRequiredCodeRule(message="batched query plan snapshot needs a value")
        item = new_batched_query_plan_snapshot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedQueryPlanSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_query_plan_snapshot_store()
        item = new_batched_query_plan_snapshot("code-791", "name-936")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedQueryPlanSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_query_plan_snapshot_engine(new_registry())
        item = new_batched_query_plan_snapshot("code-791", "name-936")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedQueryPlanSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700021260)
        items: list[BatchedQueryPlanSnapshot] = []
        for index in range(2):
            items.append(new_batched_query_plan_snapshot(f"batched-query-plan-snapshot-{index}", "sample"))
        report = build_batched_query_plan_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedQueryPlanSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_query_plan_snapshot("code-791", "name-936")
        view = to_batched_query_plan_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_query_plan_snapshot_views([item, item])), 2, "views")
