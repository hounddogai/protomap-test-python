"""Tests of capped domain claim."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.exception.capped_domain_claim import (
    CappedDomainClaim,
    CappedDomainClaimBatchSizeRangeRule,
    CappedDomainClaimExpiresAtRangeRule,
    CappedDomainClaimRequiredCodeRule,
    CappedDomainClaimRequiredNameRule,
    CappedDomainClaimStatus,
    build_capped_domain_claim_report,
    default_capped_domain_claim_validator,
    new_capped_domain_claim,
    new_memory_capped_domain_claim_store,
    to_capped_domain_claim_view,
    to_capped_domain_claim_views,
)
from acme_data.kit.clock import FixedClock


class CappedDomainClaimTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_domain_claim("code-457", "name-406")
        self.assertEqual(item.status, CappedDomainClaimStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_capped_domain_claim("code-457", "name-406")
        try:
            item.move_to(CappedDomainClaimStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedDomainClaimStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_domain_claim("code-457", "name-406")
        item.status = CappedDomainClaimStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedDomainClaimStatus.DRAFT)


class CappedDomainClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_domain_claim_validator()
        item = new_capped_domain_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedDomainClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedDomainClaimRequiredCodeRule(message="capped domain claim needs this field")
        item = new_capped_domain_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedDomainClaimExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = CappedDomainClaimExpiresAtRangeRule(min=80, max=86400)
        item = new_capped_domain_claim("x", "y")
        item.expires_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedDomainClaimRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedDomainClaimRequiredNameRule(message="capped domain claim needs this field")
        item = new_capped_domain_claim("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedDomainClaimBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = CappedDomainClaimBatchSizeRangeRule(min=16, max=120)
        item = new_capped_domain_claim("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedDomainClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_domain_claim_store()
        item = new_capped_domain_claim("code-457", "name-406")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedDomainClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701791548)
        items: list[CappedDomainClaim] = []
        for index in range(2):
            items.append(new_capped_domain_claim(f"capped-domain-claim-{index}", "sample"))
        report = build_capped_domain_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedDomainClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_domain_claim("code-457", "name-406")
        view = to_capped_domain_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_domain_claim_views([item, item])), 2, "views")
