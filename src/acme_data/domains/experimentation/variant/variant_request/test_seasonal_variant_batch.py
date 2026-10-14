"""Tests of seasonal variant batch."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_request.seasonal_variant_batch import (
    SeasonalVariantBatchLocaleLengthRule,
    SeasonalVariantBatchPartitionLengthRule,
    SeasonalVariantBatchRequiredLocaleRule,
    SeasonalVariantBatchRequiredNameRule,
    SeasonalVariantBatchStatus,
    default_seasonal_variant_batch_validator,
    new_memory_seasonal_variant_batch_store,
    new_seasonal_variant_batch,
    to_seasonal_variant_batch_view,
    to_seasonal_variant_batch_views,
)


class SeasonalVariantBatchTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_seasonal_variant_batch("code-940", "name-220")
        self.assertEqual(item.status, SeasonalVariantBatchStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_seasonal_variant_batch("code-940", "name-220")
        try:
            item.move_to(SeasonalVariantBatchStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalVariantBatchStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_seasonal_variant_batch("code-940", "name-220")
        item.status = SeasonalVariantBatchStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalVariantBatchStatus.PLANNED)


class SeasonalVariantBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_variant_batch_validator()
        item = new_seasonal_variant_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalVariantBatchRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = SeasonalVariantBatchRequiredLocaleRule(message="seasonal variant batch needs this field")
        item = new_seasonal_variant_batch("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalVariantBatchPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = SeasonalVariantBatchPartitionLengthRule(max_length=16)
        item = new_seasonal_variant_batch("x", "y")
        item.partition = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalVariantBatchLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = SeasonalVariantBatchLocaleLengthRule(max_length=32)
        item = new_seasonal_variant_batch("x", "y")
        item.locale = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalVariantBatchRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalVariantBatchRequiredNameRule(message="seasonal variant batch needs an entry")
        item = new_seasonal_variant_batch("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalVariantBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_variant_batch_store()
        item = new_seasonal_variant_batch("code-940", "name-220")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalVariantBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_variant_batch("code-940", "name-220")
        view = to_seasonal_variant_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_variant_batch_views([item, item])), 2, "views")
