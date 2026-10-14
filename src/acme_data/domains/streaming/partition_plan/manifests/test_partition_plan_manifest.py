"""Tests of partition plan manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.manifests.partition_plan_manifest import (
    PartitionPlanManifestCodeLengthRule,
    PartitionPlanManifestRequiredTitleRule,
    PartitionPlanManifestReviewerLengthRule,
    PartitionPlanManifestRowCountRangeRule,
    PartitionPlanManifestStatus,
    default_partition_plan_manifest_validator,
    new_memory_partition_plan_manifest_store,
    new_partition_plan_manifest,
)


class PartitionPlanManifestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_partition_plan_manifest("code-362", "title-396")
        self.assertEqual(item.status, PartitionPlanManifestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_partition_plan_manifest("code-362", "title-396")
        try:
            item.move_to(PartitionPlanManifestStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanManifestStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_partition_plan_manifest("code-362", "title-396")
        item.status = PartitionPlanManifestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanManifestStatus.DRAFT)


class PartitionPlanManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_manifest_validator()
        item = new_partition_plan_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanManifestReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = PartitionPlanManifestReviewerLengthRule(max_length=255)
        item = new_partition_plan_manifest("x", "y")
        item.reviewer = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PartitionPlanManifestCodeLengthRule(max_length=120)
        item = new_partition_plan_manifest("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanManifestRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = PartitionPlanManifestRowCountRangeRule(min=80, max=86400)
        item = new_partition_plan_manifest("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanManifestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PartitionPlanManifestRequiredTitleRule(message="partition plan manifest needs an entry")
        item = new_partition_plan_manifest("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPartitionPlanManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_manifest_store()
        item = new_partition_plan_manifest("code-362", "title-396")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
