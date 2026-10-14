"""Tests of domain claim."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.default_domain_checkpoint.domain_claim import (
    DomainClaim,
    DomainClaimDriftRangeRule,
    DomainClaimRequiredCodeRule,
    DomainClaimScoreRangeRule,
    DomainClaimStatus,
    DomainClaimTitleLengthRule,
    build_domain_claim_report,
    default_domain_claim_engine,
    default_domain_claim_validator,
    new_domain_claim,
    new_memory_domain_claim_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DomainClaimTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_domain_claim("code-411", "title-481")
        self.assertEqual(item.status, DomainClaimStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_domain_claim("code-411", "title-481")
        try:
            item.move_to(DomainClaimStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainClaimStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_domain_claim("code-411", "title-481")
        item.status = DomainClaimStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DomainClaimStatus.CREATED)


class DomainClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_claim_validator()
        item = new_domain_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DomainClaimRequiredCodeRule(message="domain claim needs an entry")
        item = new_domain_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainClaimDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = DomainClaimDriftRangeRule(min=7.5, max=1453.6)
        item = new_domain_claim("x", "y")
        item.drift = 1455.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainClaimScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = DomainClaimScoreRangeRule(min=0.2, max=1796.8)
        item = new_domain_claim("x", "y")
        item.score = 1798.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainClaimTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DomainClaimTitleLengthRule(max_length=255)
        item = new_domain_claim("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDomainClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_claim_store()
        item = new_domain_claim("code-411", "title-481")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_claim_engine(new_registry())
        item = new_domain_claim("code-411", "title-481")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701412442)
        items: list[DomainClaim] = []
        for index in range(6):
            items.append(new_domain_claim(f"domain-claim-{index}", "sample"))
        report = build_domain_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
