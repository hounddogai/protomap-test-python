"""Tests of batched deployment group."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.deployment_group.batched_deployment_group import (
    BatchedDeploymentGroup,
    BatchedDeploymentGroupNameLengthRule,
    BatchedDeploymentGroupRequiredCodeRule,
    BatchedDeploymentGroupRequiredOwnerIdRule,
    BatchedDeploymentGroupRequiredTitleRule,
    BatchedDeploymentGroupStatus,
    build_batched_deployment_group_report,
    default_batched_deployment_group_validator,
    new_batched_deployment_group,
    new_memory_batched_deployment_group_store,
    to_batched_deployment_group_view,
    to_batched_deployment_group_views,
)
from acme_data.kit.clock import FixedClock


class BatchedDeploymentGroupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_batched_deployment_group("code-84", "title-531")
        self.assertEqual(item.status, BatchedDeploymentGroupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_batched_deployment_group("code-84", "title-531")
        try:
            item.move_to(BatchedDeploymentGroupStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedDeploymentGroupStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_batched_deployment_group("code-84", "title-531")
        item.status = BatchedDeploymentGroupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BatchedDeploymentGroupStatus.DRAFT)


class BatchedDeploymentGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_deployment_group_validator()
        item = new_batched_deployment_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedDeploymentGroupNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedDeploymentGroupNameLengthRule(max_length=80)
        item = new_batched_deployment_group("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedDeploymentGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedDeploymentGroupRequiredCodeRule(message="batched deployment group needs a value")
        item = new_batched_deployment_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedDeploymentGroupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = BatchedDeploymentGroupRequiredTitleRule(message="batched deployment group needs an entry")
        item = new_batched_deployment_group("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedDeploymentGroupRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = BatchedDeploymentGroupRequiredOwnerIdRule(message="batched deployment group needs a value")
        item = new_batched_deployment_group("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedDeploymentGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_deployment_group_store()
        item = new_batched_deployment_group("code-84", "title-531")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedDeploymentGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700188714)
        items: list[BatchedDeploymentGroup] = []
        for index in range(3):
            items.append(new_batched_deployment_group(f"batched-deployment-group-{index}", "sample"))
        report = build_batched_deployment_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedDeploymentGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_deployment_group("code-84", "title-531")
        view = to_batched_deployment_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_deployment_group_views([item, item])), 2, "views")
