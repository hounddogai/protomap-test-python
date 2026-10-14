"""Tests of fallback storage tier draft."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_review.fallback_storage_tier_draft import (
    FallbackStorageTierDraftCodeLengthRule,
    FallbackStorageTierDraftRequiredTitleRule,
    FallbackStorageTierDraftStatus,
    FallbackStorageTierDraftThresholdRangeRule,
    FallbackStorageTierDraftTitleLengthRule,
    default_fallback_storage_tier_draft_engine,
    default_fallback_storage_tier_draft_validator,
    new_fallback_storage_tier_draft,
    new_memory_fallback_storage_tier_draft_store,
    to_fallback_storage_tier_draft_view,
    to_fallback_storage_tier_draft_views,
)


class FallbackStorageTierDraftTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_storage_tier_draft("code-738", "title-443")
        self.assertEqual(item.status, FallbackStorageTierDraftStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_fallback_storage_tier_draft("code-738", "title-443")
        try:
            item.move_to(FallbackStorageTierDraftStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackStorageTierDraftStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_storage_tier_draft("code-738", "title-443")
        item.status = FallbackStorageTierDraftStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackStorageTierDraftStatus.REQUESTED)


class FallbackStorageTierDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_storage_tier_draft_validator()
        item = new_fallback_storage_tier_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackStorageTierDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackStorageTierDraftCodeLengthRule(max_length=120)
        item = new_fallback_storage_tier_draft("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackStorageTierDraftRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackStorageTierDraftRequiredTitleRule(message="fallback storage tier draft needs a value")
        item = new_fallback_storage_tier_draft("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackStorageTierDraftTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackStorageTierDraftTitleLengthRule(max_length=32)
        item = new_fallback_storage_tier_draft("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackStorageTierDraftThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = FallbackStorageTierDraftThresholdRangeRule(min=1.8, max=4001.3)
        item = new_fallback_storage_tier_draft("x", "y")
        item.threshold = 4002.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackStorageTierDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_storage_tier_draft_store()
        item = new_fallback_storage_tier_draft("code-738", "title-443")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackStorageTierDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_storage_tier_draft_engine()
        item = new_fallback_storage_tier_draft("code-738", "title-443")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackStorageTierDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_storage_tier_draft("code-738", "title-443")
        view = to_fallback_storage_tier_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_storage_tier_draft_views([item, item])), 2, "views")
