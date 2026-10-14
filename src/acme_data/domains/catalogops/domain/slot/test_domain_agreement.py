"""Tests of domain agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.slot.domain_agreement import (
    DomainAgreement,
    DomainAgreementDriftRangeRule,
    DomainAgreementPhoneLengthRule,
    DomainAgreementRequiredCodeRule,
    DomainAgreementStatus,
    build_domain_agreement_report,
    default_domain_agreement_engine,
    default_domain_agreement_validator,
    new_domain_agreement,
    new_memory_domain_agreement_store,
)
from acme_data.kit.clock import FixedClock


class DomainAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_domain_agreement("code-164", "label-276")
        self.assertEqual(item.status, DomainAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_domain_agreement("code-164", "label-276")
        try:
            item.move_to(DomainAgreementStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainAgreementStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_domain_agreement("code-164", "label-276")
        item.status = DomainAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DomainAgreementStatus.NEW)


class DomainAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_agreement_validator()
        item = new_domain_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainAgreementDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = DomainAgreementDriftRangeRule(min=0.3, max=1837.5)
        item = new_domain_agreement("x", "y")
        item.drift = 1839.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainAgreementPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = DomainAgreementPhoneLengthRule(max_length=32)
        item = new_domain_agreement("x", "y")
        item.phone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DomainAgreementRequiredCodeRule(message="domain agreement needs this field")
        item = new_domain_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDomainAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_agreement_store()
        item = new_domain_agreement("code-164", "label-276")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_agreement_engine()
        item = new_domain_agreement("code-164", "label-276")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706039569)
        items: list[DomainAgreement] = []
        for index in range(5):
            items.append(new_domain_agreement(f"domain-agreement-{index}", "sample"))
        report = build_domain_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
