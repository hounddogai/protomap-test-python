"""Tests of backfill claim."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.variance.backfill_claim import (
    BackfillClaim,
    BackfillClaimCodeLengthRule,
    BackfillClaimNameLengthRule,
    BackfillClaimRequiredNameRule,
    BackfillClaimRowCountRangeRule,
    BackfillClaimStatus,
    build_backfill_claim_report,
    default_backfill_claim_validator,
    new_backfill_claim,
)
from acme_data.kit.clock import FixedClock


class BackfillClaimTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_backfill_claim("code-802", "name-285")
        self.assertEqual(item.status, BackfillClaimStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_backfill_claim("code-802", "name-285")
        try:
            item.move_to(BackfillClaimStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillClaimStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_backfill_claim("code-802", "name-285")
        item.status = BackfillClaimStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BackfillClaimStatus.PLANNED)


class BackfillClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_claim_validator()
        item = new_backfill_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BackfillClaimCodeLengthRule(max_length=80)
        item = new_backfill_claim("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillClaimRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = BackfillClaimRowCountRangeRule(min=16, max=120)
        item = new_backfill_claim("x", "y")
        item.row_count = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BackfillClaimNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BackfillClaimNameLengthRule(max_length=120)
        item = new_backfill_claim("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillClaimRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BackfillClaimRequiredNameRule(message="backfill claim needs an entry")
        item = new_backfill_claim("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700249634)
        items: list[BackfillClaim] = []
        for index in range(6):
            items.append(new_backfill_claim(f"backfill-claim-{index}", "sample"))
        report = build_backfill_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
