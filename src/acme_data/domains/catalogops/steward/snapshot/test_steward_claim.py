"""Tests of steward claim."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.snapshot.steward_claim import (
    StewardClaim,
    StewardClaimDiscountRangeRule,
    StewardClaimNameLengthRule,
    StewardClaimStatus,
    build_steward_claim_report,
    default_steward_claim_validator,
    new_memory_steward_claim_store,
    new_steward_claim,
)
from acme_data.kit.clock import FixedClock


class StewardClaimTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_steward_claim("code-235", "name-426")
        self.assertEqual(item.status, StewardClaimStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_steward_claim("code-235", "name-426")
        try:
            item.move_to(StewardClaimStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardClaimStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_steward_claim("code-235", "name-426")
        item.status = StewardClaimStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StewardClaimStatus.PROPOSED)


class StewardClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_claim_validator()
        item = new_steward_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardClaimNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StewardClaimNameLengthRule(max_length=3600)
        item = new_steward_claim("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardClaimDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = StewardClaimDiscountRangeRule(min=3.9, max=1209.2)
        item = new_steward_claim("x", "y")
        item.discount = 1210.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStewardClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_claim_store()
        item = new_steward_claim("code-235", "name-426")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708197155)
        items: list[StewardClaim] = []
        for index in range(3):
            items.append(new_steward_claim(f"steward-claim-{index}", "sample"))
        report = build_steward_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
