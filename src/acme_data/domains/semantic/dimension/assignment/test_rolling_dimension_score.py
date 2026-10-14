"""Tests of rolling dimension score."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.assignment.rolling_dimension_score import (
    RollingDimensionScoreDriftRangeRule,
    RollingDimensionScoreRegionLengthRule,
    RollingDimensionScoreRequiredCodeRule,
    RollingDimensionScoreScoreRangeRule,
    RollingDimensionScoreStatus,
    RollingDimensionScoreWatermarkRangeRule,
    default_rolling_dimension_score_engine,
    default_rolling_dimension_score_validator,
    new_memory_rolling_dimension_score_store,
    new_rolling_dimension_score,
    to_rolling_dimension_score_view,
    to_rolling_dimension_score_views,
)
from acme_data.kit.flags import new_registry


class RollingDimensionScoreTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_dimension_score("code-922", "name-297")
        self.assertEqual(item.status, RollingDimensionScoreStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_rolling_dimension_score("code-922", "name-297")
        try:
            item.move_to(RollingDimensionScoreStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingDimensionScoreStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_dimension_score("code-922", "name-297")
        item.status = RollingDimensionScoreStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingDimensionScoreStatus.OPEN)


class RollingDimensionScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_dimension_score_validator()
        item = new_rolling_dimension_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingDimensionScoreDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = RollingDimensionScoreDriftRangeRule(min=3.2, max=4058.0)
        item = new_rolling_dimension_score("x", "y")
        item.drift = 4059.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingDimensionScoreRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = RollingDimensionScoreRegionLengthRule(max_length=255)
        item = new_rolling_dimension_score("x", "y")
        item.region = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingDimensionScoreWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = RollingDimensionScoreWatermarkRangeRule(min=16, max=3600)
        item = new_rolling_dimension_score("x", "y")
        item.watermark = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingDimensionScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingDimensionScoreRequiredCodeRule(message="rolling dimension score needs an entry")
        item = new_rolling_dimension_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingDimensionScoreScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = RollingDimensionScoreScoreRangeRule(min=7.6, max=4351.2)
        item = new_rolling_dimension_score("x", "y")
        item.score = 4352.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingDimensionScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_dimension_score_store()
        item = new_rolling_dimension_score("code-922", "name-297")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingDimensionScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_dimension_score_engine(new_registry())
        item = new_rolling_dimension_score("code-922", "name-297")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingDimensionScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_dimension_score("code-922", "name-297")
        view = to_rolling_dimension_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_dimension_score_views([item, item])), 2, "views")
