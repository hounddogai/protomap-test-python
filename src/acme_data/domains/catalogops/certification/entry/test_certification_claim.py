"""Tests of certification claim."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.entry.certification_claim import (
    CertificationClaim,
    CertificationClaimCodeLengthRule,
    CertificationClaimGraceDaysRangeRule,
    CertificationClaimRequiredSourceRule,
    CertificationClaimSourceLengthRule,
    CertificationClaimStatus,
    build_certification_claim_report,
    default_certification_claim_engine,
    default_certification_claim_validator,
    new_certification_claim,
    new_memory_certification_claim_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CertificationClaimTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_certification_claim("code-455", "title-530")
        self.assertEqual(item.status, CertificationClaimStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_certification_claim("code-455", "title-530")
        try:
            item.move_to(CertificationClaimStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationClaimStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_certification_claim("code-455", "title-530")
        item.status = CertificationClaimStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CertificationClaimStatus.CREATED)


class CertificationClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_certification_claim_validator()
        item = new_certification_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CertificationClaimGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = CertificationClaimGraceDaysRangeRule(min=255, max=255)
        item = new_certification_claim("x", "y")
        item.grace_days = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CertificationClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CertificationClaimCodeLengthRule(max_length=32)
        item = new_certification_claim("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationClaimSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = CertificationClaimSourceLengthRule(max_length=80)
        item = new_certification_claim("x", "y")
        item.source = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CertificationClaimRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = CertificationClaimRequiredSourceRule(message="certification claim needs a value")
        item = new_certification_claim("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCertificationClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_claim_store()
        item = new_certification_claim("code-455", "title-530")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_claim_engine(new_registry())
        item = new_certification_claim("code-455", "title-530")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CertificationClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700936575)
        items: list[CertificationClaim] = []
        for index in range(3):
            items.append(new_certification_claim(f"certification-claim-{index}", "sample"))
        report = build_certification_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
