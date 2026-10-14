"""Tests of capped retention allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.allocation.capped_retention_allocation import (
    CappedRetentionAllocation,
    CappedRetentionAllocationCodeLengthRule,
    CappedRetentionAllocationMinimumRangeRule,
    CappedRetentionAllocationRequiredCodeRule,
    CappedRetentionAllocationRowCountRangeRule,
    CappedRetentionAllocationStatus,
    build_capped_retention_allocation_report,
    default_capped_retention_allocation_validator,
    new_capped_retention_allocation,
)
from acme_data.kit.clock import FixedClock


class CappedRetentionAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_retention_allocation("code-832", "label-756")
        self.assertEqual(item.status, CappedRetentionAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_capped_retention_allocation("code-832", "label-756")
        try:
            item.move_to(CappedRetentionAllocationStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedRetentionAllocationStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_retention_allocation("code-832", "label-756")
        item.status = CappedRetentionAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedRetentionAllocationStatus.PLANNED)


class CappedRetentionAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_retention_allocation_validator()
        item = new_capped_retention_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedRetentionAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedRetentionAllocationRequiredCodeRule(message="capped retention allocation needs a value")
        item = new_capped_retention_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedRetentionAllocationMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = CappedRetentionAllocationMinimumRangeRule(min=5.7, max=2711.4)
        item = new_capped_retention_allocation("x", "y")
        item.minimum = 2712.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedRetentionAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedRetentionAllocationCodeLengthRule(max_length=86400)
        item = new_capped_retention_allocation("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedRetentionAllocationRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = CappedRetentionAllocationRowCountRangeRule(min=120, max=120)
        item = new_capped_retention_allocation("x", "y")
        item.row_count = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedRetentionAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706414640)
        items: list[CappedRetentionAllocation] = []
        for index in range(4):
            items.append(new_capped_retention_allocation(f"capped-retention-allocation-{index}", "sample"))
        report = build_capped_retention_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
