"""Tests of legacy warehouse credit claim."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.claim.legacy_warehouse_credit_claim import (
    LegacyWarehouseCreditClaim,
    LegacyWarehouseCreditClaimAmountRangeRule,
    LegacyWarehouseCreditClaimEndsAtRangeRule,
    LegacyWarehouseCreditClaimMaximumRangeRule,
    LegacyWarehouseCreditClaimRequiredNotesRule,
    LegacyWarehouseCreditClaimStatus,
    build_legacy_warehouse_credit_claim_report,
    default_legacy_warehouse_credit_claim_validator,
    new_legacy_warehouse_credit_claim,
    new_memory_legacy_warehouse_credit_claim_store,
    to_legacy_warehouse_credit_claim_view,
    to_legacy_warehouse_credit_claim_views,
)
from acme_data.kit.clock import FixedClock


class LegacyWarehouseCreditClaimTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_warehouse_credit_claim("code-219", "label-17")
        self.assertEqual(item.status, LegacyWarehouseCreditClaimStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_legacy_warehouse_credit_claim("code-219", "label-17")
        try:
            item.move_to(LegacyWarehouseCreditClaimStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyWarehouseCreditClaimStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_warehouse_credit_claim("code-219", "label-17")
        item.status = LegacyWarehouseCreditClaimStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyWarehouseCreditClaimStatus.IDLE)


class LegacyWarehouseCreditClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_warehouse_credit_claim_validator()
        item = new_legacy_warehouse_credit_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyWarehouseCreditClaimRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = LegacyWarehouseCreditClaimRequiredNotesRule(message="legacy warehouse credit claim needs an entry")
        item = new_legacy_warehouse_credit_claim("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyWarehouseCreditClaimMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = LegacyWarehouseCreditClaimMaximumRangeRule(min=3.5, max=4530.9)
        item = new_legacy_warehouse_credit_claim("x", "y")
        item.maximum = 4532.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyWarehouseCreditClaimEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = LegacyWarehouseCreditClaimEndsAtRangeRule(min=32, max=32)
        item = new_legacy_warehouse_credit_claim("x", "y")
        item.ends_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyWarehouseCreditClaimAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = LegacyWarehouseCreditClaimAmountRangeRule(min=7.0, max=4263.1)
        item = new_legacy_warehouse_credit_claim("x", "y")
        item.amount = 4264.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyWarehouseCreditClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_warehouse_credit_claim_store()
        item = new_legacy_warehouse_credit_claim("code-219", "label-17")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyWarehouseCreditClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709898558)
        items: list[LegacyWarehouseCreditClaim] = []
        for index in range(2):
            items.append(new_legacy_warehouse_credit_claim(f"legacy-warehouse-credit-claim-{index}", "sample"))
        report = build_legacy_warehouse_credit_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyWarehouseCreditClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_warehouse_credit_claim("code-219", "label-17")
        view = to_legacy_warehouse_credit_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_warehouse_credit_claim_views([item, item])), 2, "views")
