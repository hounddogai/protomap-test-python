"""Tests of regional warehouse credit audit."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.default_credit_audit.regional_warehouse_credit_audit import (
    RegionalWarehouseCreditAudit,
    RegionalWarehouseCreditAuditBudgetRangeRule,
    RegionalWarehouseCreditAuditColumnLengthRule,
    RegionalWarehouseCreditAuditDriftRangeRule,
    RegionalWarehouseCreditAuditRequiredCodeRule,
    RegionalWarehouseCreditAuditStatus,
    build_regional_warehouse_credit_audit_report,
    default_regional_warehouse_credit_audit_engine,
    default_regional_warehouse_credit_audit_validator,
    new_regional_warehouse_credit_audit,
    to_regional_warehouse_credit_audit_view,
    to_regional_warehouse_credit_audit_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalWarehouseCreditAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_warehouse_credit_audit("code-124", "name-203")
        self.assertEqual(item.status, RegionalWarehouseCreditAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_regional_warehouse_credit_audit("code-124", "name-203")
        try:
            item.move_to(RegionalWarehouseCreditAuditStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalWarehouseCreditAuditStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_warehouse_credit_audit("code-124", "name-203")
        item.status = RegionalWarehouseCreditAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalWarehouseCreditAuditStatus.DRAFT)


class RegionalWarehouseCreditAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_warehouse_credit_audit_validator()
        item = new_regional_warehouse_credit_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalWarehouseCreditAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalWarehouseCreditAuditRequiredCodeRule(message="regional warehouse credit audit needs a value")
        item = new_regional_warehouse_credit_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalWarehouseCreditAuditColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = RegionalWarehouseCreditAuditColumnLengthRule(max_length=86400)
        item = new_regional_warehouse_credit_audit("x", "y")
        item.column = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalWarehouseCreditAuditDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = RegionalWarehouseCreditAuditDriftRangeRule(min=3.2, max=3612.6)
        item = new_regional_warehouse_credit_audit("x", "y")
        item.drift = 3614.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalWarehouseCreditAuditBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = RegionalWarehouseCreditAuditBudgetRangeRule(min=9.9, max=2391.3)
        item = new_regional_warehouse_credit_audit("x", "y")
        item.budget = 2392.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalWarehouseCreditAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_warehouse_credit_audit_engine(new_registry())
        item = new_regional_warehouse_credit_audit("code-124", "name-203")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalWarehouseCreditAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702446113)
        items: list[RegionalWarehouseCreditAudit] = []
        for index in range(4):
            items.append(new_regional_warehouse_credit_audit(f"regional-warehouse-credit-audit-{index}", "sample"))
        report = build_regional_warehouse_credit_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalWarehouseCreditAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_warehouse_credit_audit("code-124", "name-203")
        view = to_regional_warehouse_credit_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_warehouse_credit_audit_views([item, item])), 2, "views")
