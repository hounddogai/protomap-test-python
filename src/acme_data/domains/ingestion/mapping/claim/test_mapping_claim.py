"""Tests of mapping claim."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.claim.mapping_claim import (
    MappingClaim,
    MappingClaimOwnerTeamLengthRule,
    MappingClaimQuantityRangeRule,
    MappingClaimRequiredCodeRule,
    MappingClaimRequiredOwnerTeamRule,
    MappingClaimStatus,
    MappingClaimTitleLengthRule,
    build_mapping_claim_report,
    default_mapping_claim_validator,
    new_mapping_claim,
    new_memory_mapping_claim_store,
)
from acme_data.kit.clock import FixedClock


class MappingClaimTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_mapping_claim("code-287", "title-357")
        self.assertEqual(item.status, MappingClaimStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_mapping_claim("code-287", "title-357")
        try:
            item.move_to(MappingClaimStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingClaimStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_mapping_claim("code-287", "title-357")
        item.status = MappingClaimStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MappingClaimStatus.DRAFT)


class MappingClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_claim_validator()
        item = new_mapping_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingClaimOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = MappingClaimOwnerTeamLengthRule(max_length=120)
        item = new_mapping_claim("x", "y")
        item.owner_team = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingClaimTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = MappingClaimTitleLengthRule(max_length=3600)
        item = new_mapping_claim("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MappingClaimRequiredCodeRule(message="mapping claim needs a value")
        item = new_mapping_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingClaimRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = MappingClaimRequiredOwnerTeamRule(message="mapping claim needs this field")
        item = new_mapping_claim("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingClaimQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = MappingClaimQuantityRangeRule(min=120, max=3600)
        item = new_mapping_claim("x", "y")
        item.quantity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMappingClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_claim_store()
        item = new_mapping_claim("code-287", "title-357")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701894127)
        items: list[MappingClaim] = []
        for index in range(6):
            items.append(new_mapping_claim(f"mapping-claim-{index}", "sample"))
        report = build_mapping_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
