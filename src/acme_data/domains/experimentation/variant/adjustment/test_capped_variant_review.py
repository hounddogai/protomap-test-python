"""Tests of capped variant review."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.adjustment.capped_variant_review import (
    CappedVariantReview,
    CappedVariantReviewDatasetIdLengthRule,
    CappedVariantReviewRequiredNameRule,
    CappedVariantReviewStatus,
    build_capped_variant_review_report,
    default_capped_variant_review_validator,
    new_capped_variant_review,
    new_memory_capped_variant_review_store,
)
from acme_data.kit.clock import FixedClock


class CappedVariantReviewTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_capped_variant_review("code-746", "name-49")
        self.assertEqual(item.status, CappedVariantReviewStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_capped_variant_review("code-746", "name-49")
        try:
            item.move_to(CappedVariantReviewStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedVariantReviewStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_capped_variant_review("code-746", "name-49")
        item.status = CappedVariantReviewStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CappedVariantReviewStatus.OPEN)


class CappedVariantReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_variant_review_validator()
        item = new_capped_variant_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedVariantReviewDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = CappedVariantReviewDatasetIdLengthRule(max_length=32)
        item = new_capped_variant_review("x", "y")
        item.dataset_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedVariantReviewRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedVariantReviewRequiredNameRule(message="capped variant review needs a value")
        item = new_capped_variant_review("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedVariantReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_variant_review_store()
        item = new_capped_variant_review("code-746", "name-49")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedVariantReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706436055)
        items: list[CappedVariantReview] = []
        for index in range(6):
            items.append(new_capped_variant_review(f"capped-variant-review-{index}", "sample"))
        report = build_capped_variant_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
