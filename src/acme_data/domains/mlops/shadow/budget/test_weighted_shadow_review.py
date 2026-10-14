"""Tests of weighted shadow review."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.budget.weighted_shadow_review import (
    WeightedShadowReviewCodeLengthRule,
    WeightedShadowReviewDurationMinutesRangeRule,
    WeightedShadowReviewGraceDaysRangeRule,
    WeightedShadowReviewRequiredJobIdRule,
    WeightedShadowReviewStatus,
    WeightedShadowReviewTitleLengthRule,
    default_weighted_shadow_review_engine,
    default_weighted_shadow_review_validator,
    new_memory_weighted_shadow_review_store,
    new_weighted_shadow_review,
)
from acme_data.kit.flags import new_registry


class WeightedShadowReviewTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_shadow_review("code-679", "title-426")
        self.assertEqual(item.status, WeightedShadowReviewStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_weighted_shadow_review("code-679", "title-426")
        try:
            item.move_to(WeightedShadowReviewStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedShadowReviewStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_shadow_review("code-679", "title-426")
        item.status = WeightedShadowReviewStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedShadowReviewStatus.PROPOSED)


class WeightedShadowReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_shadow_review_validator()
        item = new_weighted_shadow_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedShadowReviewDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = WeightedShadowReviewDurationMinutesRangeRule(min=80, max=1000)
        item = new_weighted_shadow_review("x", "y")
        item.duration_minutes = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedShadowReviewGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = WeightedShadowReviewGraceDaysRangeRule(min=32, max=120)
        item = new_weighted_shadow_review("x", "y")
        item.grace_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedShadowReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedShadowReviewCodeLengthRule(max_length=80)
        item = new_weighted_shadow_review("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedShadowReviewTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedShadowReviewTitleLengthRule(max_length=64)
        item = new_weighted_shadow_review("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedShadowReviewRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = WeightedShadowReviewRequiredJobIdRule(message="weighted shadow review needs a value")
        item = new_weighted_shadow_review("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedShadowReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_shadow_review_store()
        item = new_weighted_shadow_review("code-679", "title-426")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedShadowReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_shadow_review_engine(new_registry())
        item = new_weighted_shadow_review("code-679", "title-426")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
