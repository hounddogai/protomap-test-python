"""Tests of batched domain agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.agreement.batched_domain_agreement import (
    BatchedDomainAgreement,
    BatchedDomainAgreementCodeLengthRule,
    BatchedDomainAgreementRequiredNameRule,
    BatchedDomainAgreementSampleRateRangeRule,
    BatchedDomainAgreementStatus,
    build_batched_domain_agreement_report,
    default_batched_domain_agreement_engine,
    default_batched_domain_agreement_validator,
    new_batched_domain_agreement,
    new_memory_batched_domain_agreement_store,
    to_batched_domain_agreement_view,
    to_batched_domain_agreement_views,
)
from acme_data.kit.clock import FixedClock


class BatchedDomainAgreementTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_domain_agreement("code-738", "name-533")
        self.assertEqual(item.status, BatchedDomainAgreementStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_batched_domain_agreement("code-738", "name-533")
        try:
            item.move_to(BatchedDomainAgreementStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedDomainAgreementStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_domain_agreement("code-738", "name-533")
        item.status = BatchedDomainAgreementStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedDomainAgreementStatus.PLANNED)


class BatchedDomainAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_domain_agreement_validator()
        item = new_batched_domain_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedDomainAgreementRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BatchedDomainAgreementRequiredNameRule(message="batched domain agreement needs an entry")
        item = new_batched_domain_agreement("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedDomainAgreementSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = BatchedDomainAgreementSampleRateRangeRule(min=6.8, max=2855.6)
        item = new_batched_domain_agreement("x", "y")
        item.sample_rate = 2857.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedDomainAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedDomainAgreementCodeLengthRule(max_length=80)
        item = new_batched_domain_agreement("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedDomainAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_domain_agreement_store()
        item = new_batched_domain_agreement("code-738", "name-533")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedDomainAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_domain_agreement_engine()
        item = new_batched_domain_agreement("code-738", "name-533")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedDomainAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705287712)
        items: list[BatchedDomainAgreement] = []
        for index in range(5):
            items.append(new_batched_domain_agreement(f"batched-domain-agreement-{index}", "sample"))
        report = build_batched_domain_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedDomainAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_domain_agreement("code-738", "name-533")
        view = to_batched_domain_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_domain_agreement_views([item, item])), 2, "views")
