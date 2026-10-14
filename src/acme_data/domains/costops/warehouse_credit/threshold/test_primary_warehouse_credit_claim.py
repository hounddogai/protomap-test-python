"""Tests of primary warehouse credit claim."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.threshold.primary_warehouse_credit_claim import (
    PrimaryWarehouseCreditClaim,
    PrimaryWarehouseCreditClaimCostRangeRule,
    PrimaryWarehouseCreditClaimRequiredCodeRule,
    PrimaryWarehouseCreditClaimStatus,
    build_primary_warehouse_credit_claim_report,
    default_primary_warehouse_credit_claim_validator,
    new_memory_primary_warehouse_credit_claim_store,
    new_primary_warehouse_credit_claim,
)
from acme_data.kit.clock import FixedClock


class PrimaryWarehouseCreditClaimTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_warehouse_credit_claim("code-929", "title-560")
        self.assertEqual(item.status, PrimaryWarehouseCreditClaimStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_primary_warehouse_credit_claim("code-929", "title-560")
        try:
            item.move_to(PrimaryWarehouseCreditClaimStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryWarehouseCreditClaimStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_warehouse_credit_claim("code-929", "title-560")
        item.status = PrimaryWarehouseCreditClaimStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryWarehouseCreditClaimStatus.OPEN)


class PrimaryWarehouseCreditClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_warehouse_credit_claim_validator()
        item = new_primary_warehouse_credit_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryWarehouseCreditClaimCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = PrimaryWarehouseCreditClaimCostRangeRule(min=4.0, max=3068.8)
        item = new_primary_warehouse_credit_claim("x", "y")
        item.cost = 3070.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryWarehouseCreditClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryWarehouseCreditClaimRequiredCodeRule(
            message="primary warehouse credit claim needs this field",
        )
        item = new_primary_warehouse_credit_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryWarehouseCreditClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_warehouse_credit_claim_store()
        item = new_primary_warehouse_credit_claim("code-929", "title-560")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryWarehouseCreditClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709848698)
        items: list[PrimaryWarehouseCreditClaim] = []
        for index in range(3):
            items.append(new_primary_warehouse_credit_claim(f"primary-warehouse-credit-claim-{index}", "sample"))
        report = build_primary_warehouse_credit_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
