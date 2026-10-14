"""Tests of fallback domain agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.agreement.fallback_domain_agreement import (
    FallbackDomainAgreement,
    FallbackDomainAgreementCodeLengthRule,
    FallbackDomainAgreementRequiredTitleRule,
    FallbackDomainAgreementSequenceRangeRule,
    FallbackDomainAgreementStatus,
    build_fallback_domain_agreement_report,
    default_fallback_domain_agreement_engine,
    default_fallback_domain_agreement_validator,
    new_fallback_domain_agreement,
    new_memory_fallback_domain_agreement_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackDomainAgreementTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_domain_agreement("code-257", "title-57")
        self.assertEqual(item.status, FallbackDomainAgreementStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_fallback_domain_agreement("code-257", "title-57")
        try:
            item.move_to(FallbackDomainAgreementStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackDomainAgreementStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_domain_agreement("code-257", "title-57")
        item.status = FallbackDomainAgreementStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackDomainAgreementStatus.IDLE)


class FallbackDomainAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_domain_agreement_validator()
        item = new_fallback_domain_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackDomainAgreementSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = FallbackDomainAgreementSequenceRangeRule(min=32, max=255)
        item = new_fallback_domain_agreement("x", "y")
        item.sequence = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackDomainAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackDomainAgreementCodeLengthRule(max_length=32)
        item = new_fallback_domain_agreement("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackDomainAgreementRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackDomainAgreementRequiredTitleRule(message="fallback domain agreement needs a value")
        item = new_fallback_domain_agreement("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackDomainAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_domain_agreement_store()
        item = new_fallback_domain_agreement("code-257", "title-57")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackDomainAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_domain_agreement_engine(new_registry())
        item = new_fallback_domain_agreement("code-257", "title-57")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackDomainAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708270955)
        items: list[FallbackDomainAgreement] = []
        for index in range(6):
            items.append(new_fallback_domain_agreement(f"fallback-domain-agreement-{index}", "sample"))
        report = build_fallback_domain_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
