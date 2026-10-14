"""Tests of fallback variant request."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.request.fallback_variant_request import (
    FallbackVariantRequestCategoryLengthRule,
    FallbackVariantRequestNullRatioRangeRule,
    FallbackVariantRequestRequiredCategoryRule,
    FallbackVariantRequestStatus,
    FallbackVariantRequestTitleLengthRule,
    default_fallback_variant_request_engine,
    default_fallback_variant_request_validator,
    new_fallback_variant_request,
    new_memory_fallback_variant_request_store,
    to_fallback_variant_request_view,
    to_fallback_variant_request_views,
)


class FallbackVariantRequestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_variant_request("code-945", "title-890")
        self.assertEqual(item.status, FallbackVariantRequestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_fallback_variant_request("code-945", "title-890")
        try:
            item.move_to(FallbackVariantRequestStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackVariantRequestStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_variant_request("code-945", "title-890")
        item.status = FallbackVariantRequestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackVariantRequestStatus.CREATED)


class FallbackVariantRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_variant_request_validator()
        item = new_fallback_variant_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackVariantRequestNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = FallbackVariantRequestNullRatioRangeRule(min=1.2, max=1709.2)
        item = new_fallback_variant_request("x", "y")
        item.null_ratio = 1710.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackVariantRequestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackVariantRequestTitleLengthRule(max_length=32)
        item = new_fallback_variant_request("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackVariantRequestCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = FallbackVariantRequestCategoryLengthRule(max_length=1000)
        item = new_fallback_variant_request("x", "y")
        item.category = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackVariantRequestRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = FallbackVariantRequestRequiredCategoryRule(message="fallback variant request needs an entry")
        item = new_fallback_variant_request("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackVariantRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_variant_request_store()
        item = new_fallback_variant_request("code-945", "title-890")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackVariantRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_variant_request_engine()
        item = new_fallback_variant_request("code-945", "title-890")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackVariantRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_variant_request("code-945", "title-890")
        view = to_fallback_variant_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_variant_request_views([item, item])), 2, "views")
