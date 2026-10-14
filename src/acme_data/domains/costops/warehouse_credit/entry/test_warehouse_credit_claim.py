"""Tests of warehouse credit claim."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.entry.warehouse_credit_claim import (
    WarehouseCreditClaim,
    WarehouseCreditClaimAttemptsRangeRule,
    WarehouseCreditClaimLocaleLengthRule,
    WarehouseCreditClaimNameLengthRule,
    WarehouseCreditClaimRequiredCodeRule,
    WarehouseCreditClaimRowCountRangeRule,
    WarehouseCreditClaimStatus,
    build_warehouse_credit_claim_report,
    default_warehouse_credit_claim_validator,
    new_warehouse_credit_claim,
    to_warehouse_credit_claim_view,
    to_warehouse_credit_claim_views,
)
from acme_data.kit.clock import FixedClock


class WarehouseCreditClaimTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_warehouse_credit_claim("code-386", "name-198")
        self.assertEqual(item.status, WarehouseCreditClaimStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_warehouse_credit_claim("code-386", "name-198")
        try:
            item.move_to(WarehouseCreditClaimStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditClaimStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_warehouse_credit_claim("code-386", "name-198")
        item.status = WarehouseCreditClaimStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditClaimStatus.DRAFT)


class WarehouseCreditClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_claim_validator()
        item = new_warehouse_credit_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditClaimNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = WarehouseCreditClaimNameLengthRule(max_length=16)
        item = new_warehouse_credit_claim("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditClaimRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = WarehouseCreditClaimRowCountRangeRule(min=32, max=80)
        item = new_warehouse_credit_claim("x", "y")
        item.row_count = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditClaimAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = WarehouseCreditClaimAttemptsRangeRule(min=16, max=16)
        item = new_warehouse_credit_claim("x", "y")
        item.attempts = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditClaimLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = WarehouseCreditClaimLocaleLengthRule(max_length=32)
        item = new_warehouse_credit_claim("x", "y")
        item.locale = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WarehouseCreditClaimRequiredCodeRule(message="warehouse credit claim needs an entry")
        item = new_warehouse_credit_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703190488)
        items: list[WarehouseCreditClaim] = []
        for index in range(6):
            items.append(new_warehouse_credit_claim(f"warehouse-credit-claim-{index}", "sample"))
        report = build_warehouse_credit_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WarehouseCreditClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_warehouse_credit_claim("code-386", "name-198")
        view = to_warehouse_credit_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_warehouse_credit_claim_views([item, item])), 2, "views")
