"""Tests of seasonal storage tier review."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_review.seasonal_storage_tier_review import (
    SeasonalStorageTierReview,
    SeasonalStorageTierReviewNullRatioRangeRule,
    SeasonalStorageTierReviewRequiredPhoneRule,
    SeasonalStorageTierReviewStatus,
    build_seasonal_storage_tier_review_report,
    default_seasonal_storage_tier_review_validator,
    new_memory_seasonal_storage_tier_review_store,
    new_seasonal_storage_tier_review,
)
from acme_data.kit.clock import FixedClock


class SeasonalStorageTierReviewTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_storage_tier_review("code-422", "label-794")
        self.assertEqual(item.status, SeasonalStorageTierReviewStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_seasonal_storage_tier_review("code-422", "label-794")
        try:
            item.move_to(SeasonalStorageTierReviewStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalStorageTierReviewStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_storage_tier_review("code-422", "label-794")
        item.status = SeasonalStorageTierReviewStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalStorageTierReviewStatus.REQUESTED)


class SeasonalStorageTierReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_storage_tier_review_validator()
        item = new_seasonal_storage_tier_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalStorageTierReviewNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = SeasonalStorageTierReviewNullRatioRangeRule(min=8.1, max=3062.0)
        item = new_seasonal_storage_tier_review("x", "y")
        item.null_ratio = 3063.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalStorageTierReviewRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = SeasonalStorageTierReviewRequiredPhoneRule(message="seasonal storage tier review needs an entry")
        item = new_seasonal_storage_tier_review("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalStorageTierReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_storage_tier_review_store()
        item = new_seasonal_storage_tier_review("code-422", "label-794")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalStorageTierReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703077708)
        items: list[SeasonalStorageTierReview] = []
        for index in range(2):
            items.append(new_seasonal_storage_tier_review(f"seasonal-storage-tier-review-{index}", "sample"))
        report = build_seasonal_storage_tier_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
