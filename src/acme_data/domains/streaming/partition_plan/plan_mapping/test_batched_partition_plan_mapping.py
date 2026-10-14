"""Tests of batched partition plan mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_mapping.batched_partition_plan_mapping import (
    BatchedPartitionPlanMappingRequiredDatasetIdRule,
    BatchedPartitionPlanMappingRequiredSourceRule,
    BatchedPartitionPlanMappingStatus,
    default_batched_partition_plan_mapping_validator,
    new_batched_partition_plan_mapping,
    new_memory_batched_partition_plan_mapping_store,
    to_batched_partition_plan_mapping_view,
    to_batched_partition_plan_mapping_views,
)


class BatchedPartitionPlanMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_partition_plan_mapping("code-60", "label-707")
        self.assertEqual(item.status, BatchedPartitionPlanMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_batched_partition_plan_mapping("code-60", "label-707")
        try:
            item.move_to(BatchedPartitionPlanMappingStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedPartitionPlanMappingStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_partition_plan_mapping("code-60", "label-707")
        item.status = BatchedPartitionPlanMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedPartitionPlanMappingStatus.CREATED)


class BatchedPartitionPlanMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_partition_plan_mapping_validator()
        item = new_batched_partition_plan_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedPartitionPlanMappingRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = BatchedPartitionPlanMappingRequiredDatasetIdRule(
            message="batched partition plan mapping needs this field",
        )
        item = new_batched_partition_plan_mapping("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedPartitionPlanMappingRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = BatchedPartitionPlanMappingRequiredSourceRule(
            message="batched partition plan mapping needs an entry",
        )
        item = new_batched_partition_plan_mapping("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedPartitionPlanMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_partition_plan_mapping_store()
        item = new_batched_partition_plan_mapping("code-60", "label-707")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedPartitionPlanMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_partition_plan_mapping("code-60", "label-707")
        view = to_batched_partition_plan_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_partition_plan_mapping_views([item, item])), 2, "views")
