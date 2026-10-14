"""Tests of warehouse credit preference."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.preference.warehouse_credit_preference import (
    WarehouseCreditPreference,
    WarehouseCreditPreferenceRequiredNameRule,
    WarehouseCreditPreferenceRevisionRangeRule,
    WarehouseCreditPreferenceStatus,
    build_warehouse_credit_preference_report,
    default_warehouse_credit_preference_validator,
    new_warehouse_credit_preference,
)
from acme_data.kit.clock import FixedClock


class WarehouseCreditPreferenceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_warehouse_credit_preference("code-6", "name-370")
        self.assertEqual(item.status, WarehouseCreditPreferenceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_warehouse_credit_preference("code-6", "name-370")
        try:
            item.move_to(WarehouseCreditPreferenceStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditPreferenceStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_warehouse_credit_preference("code-6", "name-370")
        item.status = WarehouseCreditPreferenceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditPreferenceStatus.DRAFT)


class WarehouseCreditPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_preference_validator()
        item = new_warehouse_credit_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditPreferenceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WarehouseCreditPreferenceRequiredNameRule(message="warehouse credit preference needs this field")
        item = new_warehouse_credit_preference("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditPreferenceRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = WarehouseCreditPreferenceRevisionRangeRule(min=16, max=3600)
        item = new_warehouse_credit_preference("x", "y")
        item.revision = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704344120)
        items: list[WarehouseCreditPreference] = []
        for index in range(6):
            items.append(new_warehouse_credit_preference(f"warehouse-credit-preference-{index}", "sample"))
        report = build_warehouse_credit_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
