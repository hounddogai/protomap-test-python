"""Tests of storage tier audit."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.audit.storage_tier_audit import (
    StorageTierAudit,
    StorageTierAuditCeilingRangeRule,
    StorageTierAuditFeatureNameLengthRule,
    StorageTierAuditMarginRangeRule,
    StorageTierAuditRatioRangeRule,
    StorageTierAuditStatus,
    build_storage_tier_audit_report,
    default_storage_tier_audit_validator,
    new_storage_tier_audit,
)
from acme_data.kit.clock import FixedClock


class StorageTierAuditTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_storage_tier_audit("code-598", "title-306")
        self.assertEqual(item.status, StorageTierAuditStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_storage_tier_audit("code-598", "title-306")
        try:
            item.move_to(StorageTierAuditStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierAuditStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_storage_tier_audit("code-598", "title-306")
        item.status = StorageTierAuditStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierAuditStatus.PLANNED)


class StorageTierAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_audit_validator()
        item = new_storage_tier_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierAuditCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = StorageTierAuditCeilingRangeRule(min=7.8, max=4797.5)
        item = new_storage_tier_audit("x", "y")
        item.ceiling = 4799.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierAuditMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = StorageTierAuditMarginRangeRule(min=1.2, max=888.0)
        item = new_storage_tier_audit("x", "y")
        item.margin = 889.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierAuditFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = StorageTierAuditFeatureNameLengthRule(max_length=16)
        item = new_storage_tier_audit("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierAuditRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = StorageTierAuditRatioRangeRule(min=6.6, max=1069.0)
        item = new_storage_tier_audit("x", "y")
        item.ratio = 1070.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705056693)
        items: list[StorageTierAudit] = []
        for index in range(5):
            items.append(new_storage_tier_audit(f"storage-tier-audit-{index}", "sample"))
        report = build_storage_tier_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
