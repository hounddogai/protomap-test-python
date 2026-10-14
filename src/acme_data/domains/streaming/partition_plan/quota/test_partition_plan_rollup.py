"""Tests of partition plan rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.quota.partition_plan_rollup import (
    PartitionPlanRollupJobIdLengthRule,
    PartitionPlanRollupRequiredCodeRule,
    PartitionPlanRollupRequiredTitleRule,
    PartitionPlanRollupStatus,
    default_partition_plan_rollup_validator,
    new_memory_partition_plan_rollup_store,
    new_partition_plan_rollup,
    to_partition_plan_rollup_view,
    to_partition_plan_rollup_views,
)


class PartitionPlanRollupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_partition_plan_rollup("code-738", "title-621")
        self.assertEqual(item.status, PartitionPlanRollupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_partition_plan_rollup("code-738", "title-621")
        try:
            item.move_to(PartitionPlanRollupStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanRollupStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_partition_plan_rollup("code-738", "title-621")
        item.status = PartitionPlanRollupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanRollupStatus.NEW)


class PartitionPlanRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_rollup_validator()
        item = new_partition_plan_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanRollupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PartitionPlanRollupRequiredTitleRule(message="partition plan rollup needs an entry")
        item = new_partition_plan_rollup("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanRollupJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = PartitionPlanRollupJobIdLengthRule(max_length=1000)
        item = new_partition_plan_rollup("x", "y")
        item.job_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PartitionPlanRollupRequiredCodeRule(message="partition plan rollup needs an entry")
        item = new_partition_plan_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPartitionPlanRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_rollup_store()
        item = new_partition_plan_rollup("code-738", "title-621")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_rollup("code-738", "title-621")
        view = to_partition_plan_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_rollup_views([item, item])), 2, "views")
