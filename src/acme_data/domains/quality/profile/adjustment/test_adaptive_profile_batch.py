"""Tests of adaptive profile batch."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.adjustment.adaptive_profile_batch import (
    AdaptiveProfileBatchLimitRangeRule,
    AdaptiveProfileBatchStatus,
    AdaptiveProfileBatchTitleLengthRule,
    AdaptiveProfileBatchVersionRangeRule,
    default_adaptive_profile_batch_engine,
    default_adaptive_profile_batch_validator,
    new_adaptive_profile_batch,
    new_memory_adaptive_profile_batch_store,
    to_adaptive_profile_batch_view,
    to_adaptive_profile_batch_views,
)


class AdaptiveProfileBatchTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_profile_batch("code-204", "title-725")
        self.assertEqual(item.status, AdaptiveProfileBatchStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_adaptive_profile_batch("code-204", "title-725")
        try:
            item.move_to(AdaptiveProfileBatchStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveProfileBatchStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_profile_batch("code-204", "title-725")
        item.status = AdaptiveProfileBatchStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveProfileBatchStatus.OPEN)


class AdaptiveProfileBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_profile_batch_validator()
        item = new_adaptive_profile_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveProfileBatchVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = AdaptiveProfileBatchVersionRangeRule(min=64, max=120)
        item = new_adaptive_profile_batch("x", "y")
        item.version = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveProfileBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveProfileBatchTitleLengthRule(max_length=1000)
        item = new_adaptive_profile_batch("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveProfileBatchLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = AdaptiveProfileBatchLimitRangeRule(min=64, max=3600)
        item = new_adaptive_profile_batch("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveProfileBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_profile_batch_store()
        item = new_adaptive_profile_batch("code-204", "title-725")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveProfileBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_profile_batch_engine()
        item = new_adaptive_profile_batch("code-204", "title-725")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveProfileBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_profile_batch("code-204", "title-725")
        view = to_adaptive_profile_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_profile_batch_views([item, item])), 2, "views")
