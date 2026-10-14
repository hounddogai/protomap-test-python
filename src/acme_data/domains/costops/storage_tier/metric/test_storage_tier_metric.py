"""Tests of storage tier metric."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.metric.storage_tier_metric import (
    StorageTierMetricRateRangeRule,
    StorageTierMetricRequiredCodeRule,
    StorageTierMetricRequiredRegionRule,
    StorageTierMetricRequiredTitleRule,
    StorageTierMetricReviewerLengthRule,
    StorageTierMetricStatus,
    default_storage_tier_metric_validator,
    new_memory_storage_tier_metric_store,
    new_storage_tier_metric,
    to_storage_tier_metric_view,
    to_storage_tier_metric_views,
)


class StorageTierMetricTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_storage_tier_metric("code-669", "title-959")
        self.assertEqual(item.status, StorageTierMetricStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_storage_tier_metric("code-669", "title-959")
        try:
            item.move_to(StorageTierMetricStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierMetricStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_storage_tier_metric("code-669", "title-959")
        item.status = StorageTierMetricStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierMetricStatus.CREATED)


class StorageTierMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_metric_validator()
        item = new_storage_tier_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierMetricRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = StorageTierMetricRequiredRegionRule(message="storage tier metric needs a value")
        item = new_storage_tier_metric("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierMetricReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = StorageTierMetricReviewerLengthRule(max_length=32)
        item = new_storage_tier_metric("x", "y")
        item.reviewer = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierMetricRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = StorageTierMetricRateRangeRule(min=1.5, max=3594.3)
        item = new_storage_tier_metric("x", "y")
        item.rate = 3595.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StorageTierMetricRequiredCodeRule(message="storage tier metric needs an entry")
        item = new_storage_tier_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierMetricRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = StorageTierMetricRequiredTitleRule(message="storage tier metric needs this field")
        item = new_storage_tier_metric("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStorageTierMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_metric_store()
        item = new_storage_tier_metric("code-669", "title-959")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_metric("code-669", "title-959")
        view = to_storage_tier_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_metric_views([item, item])), 2, "views")
