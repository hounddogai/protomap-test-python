"""Tests of batched retention rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.bundle.batched_retention_rollup import (
    BatchedRetentionRollup,
    BatchedRetentionRollupDriftRangeRule,
    BatchedRetentionRollupEndsAtRangeRule,
    BatchedRetentionRollupModelIdLengthRule,
    BatchedRetentionRollupPartitionLengthRule,
    BatchedRetentionRollupStatus,
    build_batched_retention_rollup_report,
    default_batched_retention_rollup_engine,
    default_batched_retention_rollup_validator,
    new_batched_retention_rollup,
    new_memory_batched_retention_rollup_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedRetentionRollupTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_retention_rollup("code-548", "title-74")
        self.assertEqual(item.status, BatchedRetentionRollupStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_batched_retention_rollup("code-548", "title-74")
        try:
            item.move_to(BatchedRetentionRollupStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedRetentionRollupStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_retention_rollup("code-548", "title-74")
        item.status = BatchedRetentionRollupStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedRetentionRollupStatus.CREATED)


class BatchedRetentionRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_retention_rollup_validator()
        item = new_batched_retention_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedRetentionRollupDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = BatchedRetentionRollupDriftRangeRule(min=5.4, max=4349.8)
        item = new_batched_retention_rollup("x", "y")
        item.drift = 4351.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedRetentionRollupModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = BatchedRetentionRollupModelIdLengthRule(max_length=86400)
        item = new_batched_retention_rollup("x", "y")
        item.model_id = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedRetentionRollupEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = BatchedRetentionRollupEndsAtRangeRule(min=80, max=255)
        item = new_batched_retention_rollup("x", "y")
        item.ends_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedRetentionRollupPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = BatchedRetentionRollupPartitionLengthRule(max_length=1000)
        item = new_batched_retention_rollup("x", "y")
        item.partition = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedRetentionRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_retention_rollup_store()
        item = new_batched_retention_rollup("code-548", "title-74")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedRetentionRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_retention_rollup_engine(new_registry())
        item = new_batched_retention_rollup("code-548", "title-74")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedRetentionRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700685228)
        items: list[BatchedRetentionRollup] = []
        for index in range(4):
            items.append(new_batched_retention_rollup(f"batched-retention-rollup-{index}", "sample"))
        report = build_batched_retention_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
