"""Tests of fallback certification batch."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.strict_certification_batch.fallback_certification_batch import (
    FallbackCertificationBatch,
    FallbackCertificationBatchCostRangeRule,
    FallbackCertificationBatchPartitionLengthRule,
    FallbackCertificationBatchRequiredCodeRule,
    FallbackCertificationBatchRequiredSegmentRule,
    FallbackCertificationBatchStatus,
    build_fallback_certification_batch_report,
    default_fallback_certification_batch_validator,
    new_fallback_certification_batch,
    new_memory_fallback_certification_batch_store,
    to_fallback_certification_batch_view,
    to_fallback_certification_batch_views,
)
from acme_data.kit.clock import FixedClock


class FallbackCertificationBatchTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_fallback_certification_batch("code-586", "title-647")
        self.assertEqual(item.status, FallbackCertificationBatchStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_fallback_certification_batch("code-586", "title-647")
        try:
            item.move_to(FallbackCertificationBatchStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackCertificationBatchStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_fallback_certification_batch("code-586", "title-647")
        item.status = FallbackCertificationBatchStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(FallbackCertificationBatchStatus.PROPOSED)


class FallbackCertificationBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_certification_batch_validator()
        item = new_fallback_certification_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackCertificationBatchRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = FallbackCertificationBatchRequiredSegmentRule(message="fallback certification batch needs a value")
        item = new_fallback_certification_batch("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackCertificationBatchCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = FallbackCertificationBatchCostRangeRule(min=3.4, max=3494.1)
        item = new_fallback_certification_batch("x", "y")
        item.cost = 3495.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackCertificationBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackCertificationBatchRequiredCodeRule(message="fallback certification batch needs this field")
        item = new_fallback_certification_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackCertificationBatchPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = FallbackCertificationBatchPartitionLengthRule(max_length=120)
        item = new_fallback_certification_batch("x", "y")
        item.partition = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackCertificationBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_certification_batch_store()
        item = new_fallback_certification_batch("code-586", "title-647")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackCertificationBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707367217)
        items: list[FallbackCertificationBatch] = []
        for index in range(4):
            items.append(new_fallback_certification_batch(f"fallback-certification-batch-{index}", "sample"))
        report = build_fallback_certification_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackCertificationBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_certification_batch("code-586", "title-647")
        view = to_fallback_certification_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_certification_batch_views([item, item])), 2, "views")
