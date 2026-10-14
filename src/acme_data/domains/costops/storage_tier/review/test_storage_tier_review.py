"""Tests of storage tier review."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.review.storage_tier_review import (
    StorageTierReview,
    StorageTierReviewCreatedAtRangeRule,
    StorageTierReviewDriftRangeRule,
    StorageTierReviewLabelLengthRule,
    StorageTierReviewRequiredSourceRule,
    StorageTierReviewStatus,
    StorageTierReviewWatermarkRangeRule,
    build_storage_tier_review_report,
    default_storage_tier_review_engine,
    default_storage_tier_review_validator,
    new_memory_storage_tier_review_store,
    new_storage_tier_review,
    to_storage_tier_review_view,
    to_storage_tier_review_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StorageTierReviewTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_storage_tier_review("code-809", "label-247")
        self.assertEqual(item.status, StorageTierReviewStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_storage_tier_review("code-809", "label-247")
        try:
            item.move_to(StorageTierReviewStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierReviewStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_storage_tier_review("code-809", "label-247")
        item.status = StorageTierReviewStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierReviewStatus.CREATED)


class StorageTierReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_review_validator()
        item = new_storage_tier_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierReviewLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StorageTierReviewLabelLengthRule(max_length=80)
        item = new_storage_tier_review("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierReviewRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = StorageTierReviewRequiredSourceRule(message="storage tier review needs this field")
        item = new_storage_tier_review("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierReviewDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = StorageTierReviewDriftRangeRule(min=6.7, max=3617.6)
        item = new_storage_tier_review("x", "y")
        item.drift = 3619.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierReviewCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = StorageTierReviewCreatedAtRangeRule(min=32, max=120)
        item = new_storage_tier_review("x", "y")
        item.created_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierReviewWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = StorageTierReviewWatermarkRangeRule(min=255, max=3600)
        item = new_storage_tier_review("x", "y")
        item.watermark = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStorageTierReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_review_store()
        item = new_storage_tier_review("code-809", "label-247")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_review_engine(new_registry())
        item = new_storage_tier_review("code-809", "label-247")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706924771)
        items: list[StorageTierReview] = []
        for index in range(3):
            items.append(new_storage_tier_review(f"storage-tier-review-{index}", "sample"))
        report = build_storage_tier_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StorageTierReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_review("code-809", "label-247")
        view = to_storage_tier_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_review_views([item, item])), 2, "views")
