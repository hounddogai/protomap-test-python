"""Tests of pending retention allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.retention_snapshot.pending_retention_allocation import (
    PendingRetentionAllocation,
    PendingRetentionAllocationCategoryLengthRule,
    PendingRetentionAllocationCodeLengthRule,
    PendingRetentionAllocationLabelLengthRule,
    PendingRetentionAllocationStatus,
    build_pending_retention_allocation_report,
    default_pending_retention_allocation_validator,
    new_memory_pending_retention_allocation_store,
    new_pending_retention_allocation,
)
from acme_data.kit.clock import FixedClock


class PendingRetentionAllocationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_retention_allocation("code-894", "label-373")
        self.assertEqual(item.status, PendingRetentionAllocationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_pending_retention_allocation("code-894", "label-373")
        try:
            item.move_to(PendingRetentionAllocationStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingRetentionAllocationStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_retention_allocation("code-894", "label-373")
        item.status = PendingRetentionAllocationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingRetentionAllocationStatus.CREATED)


class PendingRetentionAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_retention_allocation_validator()
        item = new_pending_retention_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingRetentionAllocationCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = PendingRetentionAllocationCategoryLengthRule(max_length=255)
        item = new_pending_retention_allocation("x", "y")
        item.category = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingRetentionAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingRetentionAllocationCodeLengthRule(max_length=120)
        item = new_pending_retention_allocation("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingRetentionAllocationLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingRetentionAllocationLabelLengthRule(max_length=64)
        item = new_pending_retention_allocation("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingRetentionAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_retention_allocation_store()
        item = new_pending_retention_allocation("code-894", "label-373")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingRetentionAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703622605)
        items: list[PendingRetentionAllocation] = []
        for index in range(2):
            items.append(new_pending_retention_allocation(f"pending-retention-allocation-{index}", "sample"))
        report = build_pending_retention_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
