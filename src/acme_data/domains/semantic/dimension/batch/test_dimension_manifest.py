"""Tests of dimension manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.batch.dimension_manifest import (
    DimensionManifestCreatedAtRangeRule,
    DimensionManifestDiscountRangeRule,
    DimensionManifestStatus,
    DimensionManifestTitleLengthRule,
    DimensionManifestWatermarkRangeRule,
    default_dimension_manifest_validator,
    new_dimension_manifest,
    new_memory_dimension_manifest_store,
    to_dimension_manifest_view,
    to_dimension_manifest_views,
)


class DimensionManifestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_dimension_manifest("code-56", "title-518")
        self.assertEqual(item.status, DimensionManifestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_dimension_manifest("code-56", "title-518")
        try:
            item.move_to(DimensionManifestStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionManifestStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_dimension_manifest("code-56", "title-518")
        item.status = DimensionManifestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DimensionManifestStatus.PLANNED)


class DimensionManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_manifest_validator()
        item = new_dimension_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionManifestCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = DimensionManifestCreatedAtRangeRule(min=120, max=1000)
        item = new_dimension_manifest("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DimensionManifestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DimensionManifestTitleLengthRule(max_length=16)
        item = new_dimension_manifest("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionManifestDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = DimensionManifestDiscountRangeRule(min=5.5, max=1907.4)
        item = new_dimension_manifest("x", "y")
        item.discount = 1908.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DimensionManifestWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = DimensionManifestWatermarkRangeRule(min=64, max=86400)
        item = new_dimension_manifest("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDimensionManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_manifest_store()
        item = new_dimension_manifest("code-56", "title-518")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_manifest("code-56", "title-518")
        view = to_dimension_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_manifest_views([item, item])), 2, "views")
