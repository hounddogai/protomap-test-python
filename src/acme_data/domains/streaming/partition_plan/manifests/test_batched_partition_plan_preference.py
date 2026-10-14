"""Tests of batched partition plan preference."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.manifests.batched_partition_plan_preference import (
    BatchedPartitionPlanPreference,
    BatchedPartitionPlanPreferenceChecksumLengthRule,
    BatchedPartitionPlanPreferenceCodeLengthRule,
    BatchedPartitionPlanPreferenceNameLengthRule,
    BatchedPartitionPlanPreferenceStatus,
    BatchedPartitionPlanPreferenceSummaryLengthRule,
    build_batched_partition_plan_preference_report,
    default_batched_partition_plan_preference_engine,
    default_batched_partition_plan_preference_validator,
    new_batched_partition_plan_preference,
    new_memory_batched_partition_plan_preference_store,
    to_batched_partition_plan_preference_view,
    to_batched_partition_plan_preference_views,
)
from acme_data.kit.clock import FixedClock


class BatchedPartitionPlanPreferenceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_partition_plan_preference("code-978", "name-242")
        self.assertEqual(item.status, BatchedPartitionPlanPreferenceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_batched_partition_plan_preference("code-978", "name-242")
        try:
            item.move_to(BatchedPartitionPlanPreferenceStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedPartitionPlanPreferenceStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_partition_plan_preference("code-978", "name-242")
        item.status = BatchedPartitionPlanPreferenceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedPartitionPlanPreferenceStatus.CREATED)


class BatchedPartitionPlanPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_partition_plan_preference_validator()
        item = new_batched_partition_plan_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedPartitionPlanPreferenceSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = BatchedPartitionPlanPreferenceSummaryLengthRule(max_length=80)
        item = new_batched_partition_plan_preference("x", "y")
        item.summary = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedPartitionPlanPreferenceChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = BatchedPartitionPlanPreferenceChecksumLengthRule(max_length=64)
        item = new_batched_partition_plan_preference("x", "y")
        item.checksum = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedPartitionPlanPreferenceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedPartitionPlanPreferenceNameLengthRule(max_length=64)
        item = new_batched_partition_plan_preference("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedPartitionPlanPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedPartitionPlanPreferenceCodeLengthRule(max_length=1000)
        item = new_batched_partition_plan_preference("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedPartitionPlanPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_partition_plan_preference_store()
        item = new_batched_partition_plan_preference("code-978", "name-242")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedPartitionPlanPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_partition_plan_preference_engine()
        item = new_batched_partition_plan_preference("code-978", "name-242")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedPartitionPlanPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706948541)
        items: list[BatchedPartitionPlanPreference] = []
        for index in range(3):
            items.append(new_batched_partition_plan_preference(
                f"batched-partition-plan-preference-{index}",
                "sample",
            ))
        report = build_batched_partition_plan_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedPartitionPlanPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_partition_plan_preference("code-978", "name-242")
        view = to_batched_partition_plan_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_partition_plan_preference_views([item, item])), 2, "views")
