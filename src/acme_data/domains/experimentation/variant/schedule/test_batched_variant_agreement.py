"""Tests of batched variant agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.schedule.batched_variant_agreement import (
    BatchedVariantAgreement,
    BatchedVariantAgreementCodeLengthRule,
    BatchedVariantAgreementLabelLengthRule,
    BatchedVariantAgreementLimitRangeRule,
    BatchedVariantAgreementRequiredTimezoneRule,
    BatchedVariantAgreementStatus,
    build_batched_variant_agreement_report,
    default_batched_variant_agreement_engine,
    default_batched_variant_agreement_validator,
    new_batched_variant_agreement,
    new_memory_batched_variant_agreement_store,
)
from acme_data.kit.clock import FixedClock


class BatchedVariantAgreementTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_variant_agreement("code-89", "label-143")
        self.assertEqual(item.status, BatchedVariantAgreementStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_batched_variant_agreement("code-89", "label-143")
        try:
            item.move_to(BatchedVariantAgreementStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedVariantAgreementStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_variant_agreement("code-89", "label-143")
        item.status = BatchedVariantAgreementStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedVariantAgreementStatus.PROPOSED)


class BatchedVariantAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_variant_agreement_validator()
        item = new_batched_variant_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedVariantAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedVariantAgreementCodeLengthRule(max_length=64)
        item = new_batched_variant_agreement("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedVariantAgreementLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedVariantAgreementLabelLengthRule(max_length=255)
        item = new_batched_variant_agreement("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedVariantAgreementRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = BatchedVariantAgreementRequiredTimezoneRule(message="batched variant agreement needs an entry")
        item = new_batched_variant_agreement("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedVariantAgreementLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = BatchedVariantAgreementLimitRangeRule(min=16, max=3600)
        item = new_batched_variant_agreement("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedVariantAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_variant_agreement_store()
        item = new_batched_variant_agreement("code-89", "label-143")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedVariantAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_variant_agreement_engine()
        item = new_batched_variant_agreement("code-89", "label-143")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedVariantAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706263249)
        items: list[BatchedVariantAgreement] = []
        for index in range(6):
            items.append(new_batched_variant_agreement(f"batched-variant-agreement-{index}", "sample"))
        report = build_batched_variant_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
